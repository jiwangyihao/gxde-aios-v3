// Metrology only: own a selection or map our own tiny override-redirect window.
// No synthetic input and no product process. Refuse any display except the private Xvfb.
#include <xcb/xcb.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {
bool isEnv(const char *key,const char *value) {
    const char *p=std::getenv(key); return p && !std::strcmp(p,value);
}
bool privateNs(const char *key,const char *path) {
    char buf[96]; const auto n=readlink(path,buf,sizeof buf-1); const char *parent=std::getenv(key);
    if(n<1 || n>=ssize_t(sizeof buf-1) || !parent || !*parent)return false;
    buf[n]=0; return std::strcmp(buf,parent)!=0;
}
bool privateServer(xcb_connection_t *c) {
    ucred peer{}; socklen_t len=sizeof peer;
    if(getsockopt(xcb_get_file_descriptor(c),SOL_SOCKET,SO_PEERCRED,&peer,&len) || len!=sizeof peer || peer.pid<=1 || peer.uid!=getuid())return false;
    char path[64]; std::snprintf(path,sizeof path,"/proc/%d/exe",peer.pid);
    struct stat actual{},expected{};
    return !stat(path,&actual) && !stat("/usr/bin/Xvfb",&expected) && actual.st_dev==expected.st_dev && actual.st_ino==expected.st_ino;
}
template<class T> auto take(T *p){return std::unique_ptr<T,decltype(&std::free)>(p,std::free);}
}
int main(int argc,char **argv) {
    if(argc!=2 || (!isEnv("F032_CASE","calibration")) || !isEnv("DISPLAY",":96") || !isEnv("XDG_RUNTIME_DIR","/run/f032") ||
       !privateNs("F032_OUTER_PID","/proc/self/ns/pid") || !privateNs("F032_OUTER_NET","/proc/self/ns/net"))return 64;
    const bool source=!std::strcmp(argv[1],"source"); if(!source && std::strcmp(argv[1],"panel"))return 64;
    std::unique_ptr<xcb_connection_t,decltype(&xcb_disconnect)> conn(xcb_connect(nullptr,nullptr),xcb_disconnect);
    auto *c=conn.get(); if(!c || xcb_connection_has_error(c) || !privateServer(c))return 65;
    const auto roots=xcb_setup_roots_iterator(xcb_get_setup(c)); if(!roots.rem)return 65;
    const auto xid=xcb_generate_id(c); const uint32_t overrideRedirect=1;
    auto ok=[&](xcb_void_cookie_t ck){return !take(xcb_request_check(c,ck)) && !xcb_connection_has_error(c);};
    if(!ok(xcb_create_window_checked(c,XCB_COPY_FROM_PARENT,xid,roots.data->root,8,8,16,12,0,XCB_WINDOW_CLASS_INPUT_OUTPUT,
        XCB_COPY_FROM_PARENT,XCB_CW_OVERRIDE_REDIRECT,&overrideRedirect)))return 66;
    constexpr char name[]="XdndSelection";
    auto atom=take(xcb_intern_atom_reply(c,xcb_intern_atom(c,0,sizeof name-1,name),nullptr)); if(!atom)return 66;
    auto state=[&](){auto a=take(xcb_get_window_attributes_reply(c,xcb_get_window_attributes(c,xid),nullptr));return a?int(a->map_state):-1;};
    std::printf("{\"event\":\"ready\",\"xid\":%u,\"state\":%d}\n",xid,state());std::fflush(stdout);
    char line[32];
    while(std::fgets(line,sizeof line,stdin)){
        if(!std::strcmp(line,"claim\n") && source){
            if(!ok(xcb_set_selection_owner_checked(c,xid,atom->atom,XCB_CURRENT_TIME)))return 67;
            auto owner=take(xcb_get_selection_owner_reply(c,xcb_get_selection_owner(c,atom->atom),nullptr)); if(!owner || owner->owner!=xid)return 67;
        }else if(!std::strcmp(line,"flash\n")){
            // Submit adjacent requests; do not wait for a sampler between map and unmap.
            auto map=xcb_map_window_checked(c,xid);auto unmap=xcb_unmap_window_checked(c,xid);
            if(!ok(map) || !ok(unmap))return 68;
        }else if(!std::strcmp(line,"show\n") && !source){
            if(!ok(xcb_map_window_checked(c,xid)))return 68;
        }else if(std::strcmp(line,"state\n"))return 64;
        const int mapped=state(); if(mapped<0)return 69;
        std::printf("{\"xid\":%u,\"state\":%d}\n",xid,mapped);std::fflush(stdout);
    }
    return 0;
}
