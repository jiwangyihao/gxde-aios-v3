// Observe only metadata on the disposable X display. X MapNotify has no timestamp:
// bracket it with PropertyNotify timestamps on our own unmapped probe window.
#include <xcb/xcb.h>
#include <xcb/xfixes.h>
#include <xcb/res.h>
#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <poll.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace {
using namespace std::chrono;
template<class T> auto take(T *p) { return std::unique_ptr<T, decltype(&std::free)>(p, std::free); }
bool envIs(const char *name, const char *s) {const auto *v=std::getenv(name);return v && std::strcmp(v,s)==0;}
bool separate(const char *name, const char *path) {
    char value[96]; const auto n=readlink(path,value,sizeof(value)-1);const auto *outer=std::getenv(name);
    if(n<1 || n>=ssize_t(sizeof(value)-1) || !outer || !*outer)return false;
    value[n]=0;return std::strcmp(outer,value)!=0;
}
bool executable(int pid,const char *path) {
    char proc[64];struct stat actual{},expected{};
    std::snprintf(proc,sizeof proc,"/proc/%d/exe",pid);
    return pid>1 && !stat(proc,&actual) && !stat(path,&expected) && actual.st_dev==expected.st_dev && actual.st_ino==expected.st_ino;
}
int pidArg(const char *s) {int n=0;const auto *end=s+std::strlen(s);const auto [p,ec]=std::from_chars(s,end,n);return ec==std::errc{} && p==end?n:0;}
xcb_atom_t atom(xcb_connection_t *c,const char *s){auto r=take(xcb_intern_atom_reply(c,xcb_intern_atom(c,0,std::strlen(s),s),nullptr));return r?r->atom:xcb_atom_t(XCB_NONE);}
int resourcePid(xcb_connection_t *c,xcb_window_t id){
    xcb_res_client_id_spec_t spec{id,XCB_RES_CLIENT_ID_MASK_LOCAL_CLIENT_PID};
    auto r=take(xcb_res_query_client_ids_reply(c,xcb_res_query_client_ids(c,1,&spec),nullptr));
    if(r)for(auto it=xcb_res_query_client_ids_ids_iterator(r.get());it.rem;xcb_res_client_id_value_next(&it))
        if((it.data->spec.mask & XCB_RES_CLIENT_ID_MASK_LOCAL_CLIENT_PID) && xcb_res_client_id_value_value_length(it.data)==1)
            return int(*xcb_res_client_id_value_value(it.data));
    return -1;
}
int observe(xcb_connection_t *c,int app,int source,bool journal){
    auto screen=xcb_setup_roots_iterator(xcb_get_setup(c));if(!screen.rem)return 3;
    const auto root=screen.data->root;
    auto ext=xcb_get_extension_data(c,&xcb_xfixes_id);if(!ext || !ext->present)return 3;
    auto fixes=take(xcb_xfixes_query_version_reply(c,xcb_xfixes_query_version(c,1,0),nullptr));
    auto res=take(xcb_res_query_version_reply(c,xcb_res_query_version(c,1,2),nullptr));
    if(!fixes || !res || fixes->major_version<1 || res->server_major<1 || (res->server_major==1 && res->server_minor<2))return 3;
    const auto selection=atom(c,"XdndSelection"),tick=atom(c,"_F032_OWN_CLOCK");
    const auto seal=journal?atom(c,"_F032_JOURNAL_END"):xcb_atom_t(XCB_NONE);
    const auto release=journal?atom(c,"_F032_BUTTON_UP_FENCE"):xcb_atom_t(XCB_NONE);
    auto initial=take(xcb_get_selection_owner_reply(c,xcb_get_selection_owner(c,selection),nullptr));
    if(!tick || !selection || !initial || (journal && (!seal || !release)))return 4;
    // A prior Qt drag may retain the same XID. Start only on a fresh ownership event.
    if(initial->owner!=XCB_NONE && (!journal || resourcePid(c,initial->owner)!=source))return 4;
    const auto witness=xcb_generate_id(c);const uint32_t properties=XCB_EVENT_MASK_PROPERTY_CHANGE, maps=XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY;
    auto ok=[&](xcb_void_cookie_t k){return !take(xcb_request_check(c,k));};
    if(!ok(xcb_create_window_checked(c,0,witness,root,0,0,1,1,0,XCB_WINDOW_CLASS_INPUT_ONLY,XCB_COPY_FROM_PARENT,XCB_CW_EVENT_MASK,&properties)) ||
       !ok(xcb_change_window_attributes_checked(c,root,XCB_CW_EVENT_MASK,&maps)) ||
       !ok(xcb_xfixes_select_selection_input_checked(c,witness,selection,XCB_XFIXES_SELECTION_EVENT_MASK_SET_SELECTION_OWNER)))return 5;
    struct Map { xcb_window_t xid; uint32_t preceding, following; bool bracketed, unmapped; };
    std::vector<Map> ownedMaps;
    xcb_window_t owner=XCB_NONE, wanted=XCB_NONE;uint32_t start=0,last=0,value=0;bool sawMarker=false;
    unsigned unknownMaps=0;
    bool sealing=false,releaseSent=false;
    auto fence=[&](xcb_atom_t a){xcb_change_property(c,XCB_PROP_MODE_REPLACE,witness,a,XCB_ATOM_CARDINAL,32,1,&value);xcb_flush(c);};
    auto ping=[&]{++value;xcb_change_property(c,XCB_PROP_MODE_REPLACE,witness,tick,XCB_ATOM_CARDINAL,32,1,&value);xcb_flush(c);};
    const auto deadline=steady_clock::now()+seconds(8);auto next=steady_clock::now();
    while(steady_clock::now()<deadline && !xcb_connection_has_error(c)){
        if(steady_clock::now()>=next){ping();next=steady_clock::now()+milliseconds(2);}
        while(auto event=take(xcb_poll_for_event(c))){
            const auto type=event->response_type;if(type & 0x80)continue;
            if(type==XCB_PROPERTY_NOTIFY){
                auto *e=reinterpret_cast<const xcb_property_notify_event_t*>(event.get());
                if(e->window!=witness || (e->atom!=tick && e->atom!=seal && e->atom!=release))continue;
                for(auto &m:ownedMaps) if(!m.bracketed) {m.following=e->time;m.bracketed=true;}
                if(journal && e->atom==release){
                    std::printf(R"({"e":"releaseFence","serverMs":%u,"elapsedMs":%u})" "\n",e->time,e->time-start);std::fflush(stdout);
                }else if(journal && e->atom==seal){
                    // X orders this marker after all server events covered by the journal.
                    std::printf(R"({"e":"journal","ownerXid":%u,"sourcePid":%d,"desktopPid":%d,"xdndServerMs":%u,"endServerMs":%u,"unknownOverrideMaps":%u,"maps":[)",owner,source,app,start,e->time,unknownMaps);
                    for(size_t i=0;i<ownedMaps.size();++i){const auto &m=ownedMaps[i];
                        const auto lower=int32_t(m.preceding-start)>0?m.preceding-start:0;
                        std::printf(R"(%s{"xid":%u,"lowerMs":%u,"upperMs":%u,"unmapped":%s})",i?",":"",m.xid,lower,m.following-start,m.unmapped?"true":"false");
                    }
                    std::puts("]}");return 0;
                }
                if(!sawMarker){std::puts("{\"e\":\"ready\"}");std::fflush(stdout);sawMarker=true;}
                last=e->time;
            }else if(type==ext->first_event+XCB_XFIXES_SELECTION_NOTIFY){
                auto *e=reinterpret_cast<const xcb_xfixes_selection_notify_event_t*>(event.get());
                if(e->selection!=selection || e->subtype!=XCB_XFIXES_SELECTION_EVENT_SET_SELECTION_OWNER)continue;
                if(journal && !e->owner)continue; // selection relinquishment is not a physical button-up
                if(owner || !e->owner || resourcePid(c,e->owner)!=source)return 7;
                owner=e->owner;start=e->timestamp; // server event time, not a source-provided selection timestamp
                if(journal){std::printf(R"({"e":"owner","xid":%u,"serverMs":%u})" "\n",owner,start);std::fflush(stdout);}
            }else if(type==XCB_MAP_NOTIFY && owner){
                const auto *e=reinterpret_cast<const xcb_map_notify_event_t*>(event.get());
                if(e->event==root && e->override_redirect){
                    const int pid=resourcePid(c,e->window);
                    if(pid<0){++unknownMaps;continue;}
                    if(pid!=app)continue;
                    if(!sawMarker)return 8;
                    ownedMaps.push_back({e->window,last,0,false,false});ping();
                }
            }else if(type==XCB_UNMAP_NOTIFY || type==XCB_DESTROY_NOTIFY){
                const auto id=type==XCB_UNMAP_NOTIFY ? reinterpret_cast<const xcb_unmap_notify_event_t*>(event.get())->window
                                                     : reinterpret_cast<const xcb_destroy_notify_event_t*>(event.get())->window;
                for(auto &m:ownedMaps)if(m.xid==id)m.unmapped=true;
            }
        }
        // Window naming and mapping are separate X requests. Correlate the independently
        // identified visible XID to the stored MapNotify, not the title present at MapNotify.
        for(const auto &m:ownedMaps) if(wanted==m.xid && m.bracketed && !m.unmapped){
            const uint32_t lower=int32_t(m.preceding-start)>0 ? m.preceding-start : 0, upper=m.following-start;
            if(upper>8000 || lower>upper || resourcePid(c,wanted)!=app)return 6;
            std::printf(R"({"e":"measured","ownerXid":%u,"sourcePid":%d,"panelXid":%u,"desktopPid":%d,"xdndServerMs":%u,"precedingMarkerMs":%u,"followingMarkerMs":%u,"lowerMs":%u,"upperMs":%u})" "\n",
                        owner,source,wanted,app,start,m.preceding,m.following,lower,upper);
            return 0;
        }
        pollfd fds[]={{xcb_get_file_descriptor(c),POLLIN,0},{wanted||sealing?-1:STDIN_FILENO,POLLIN,0}};
        if(poll(fds,2,2)>0 && (fds[1].revents&(POLLIN|POLLHUP))){
            char buf[32];if(!std::fgets(buf,sizeof buf,stdin))return 10;
            if(journal){
                if(!owner)return 10;
                if(!std::strcmp(buf,"end\n")){sealing=true;fence(seal);continue;}
                if(!releaseSent && !std::strcmp(buf,"release\n")){
                    auto p=take(xcb_query_pointer_reply(c,xcb_query_pointer(c,root),nullptr));
                    if(!p || (p->mask&XCB_KEY_BUT_MASK_BUTTON_1))return 10;
                    releaseSent=true;fence(release);continue;
                }
                return 10;
            }
            const auto *end=std::strchr(buf,'\n');if(!end)return 10;
            const auto [p,ec]=std::from_chars(buf,end,wanted);if(ec!=std::errc{} || p!=end || !wanted)return 10;
        }
    }
    std::fprintf(stderr,"timing incomplete: owner=%u requestedXid=%u mapCandidates=%zu\n",owner,wanted,ownedMaps.size());return 9;
}
}
int main(int argc,char **argv){
    const bool journal=argc==4 && !std::strcmp(argv[3],"--journal");
    if((argc!=3 && !journal) || !envIs("DISPLAY",":96") || !envIs("XDG_CURRENT_DESKTOP","W5-F032") || !envIs("HOME","/tmp/f032-home") ||
       !envIs("XDG_RUNTIME_DIR","/run/f032") || !envIs("QT_QPA_PLATFORM","xcb") || !separate("F032_OUTER_PID","/proc/self/ns/pid") || !separate("F032_OUTER_NET","/proc/self/ns/net"))return 64;
    const int app=pidArg(argv[1]),source=pidArg(argv[2]);if(!executable(app,"/w5/desktop")||!executable(source,"/w5/drag")||app==source)return 64;
    std::unique_ptr<xcb_connection_t,decltype(&xcb_disconnect)> c(xcb_connect(nullptr,nullptr),xcb_disconnect);
    if(!c || xcb_connection_has_error(c.get()))return 65;
    struct ucred peer{};socklen_t n=sizeof peer;
    if(getsockopt(xcb_get_file_descriptor(c.get()),SOL_SOCKET,SO_PEERCRED,&peer,&n) || n!=sizeof peer || peer.uid!=getuid() || !executable(peer.pid,"/usr/bin/Xvfb"))return 65;
    return observe(c.get(),app,source,journal);
}
