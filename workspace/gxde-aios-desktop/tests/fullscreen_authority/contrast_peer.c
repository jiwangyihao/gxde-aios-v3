// Private GXDE Wayland contrast client. Requests are never reported as observed state.
#define _GNU_SOURCE
#include <wayland-client.h>
#include "xdg-shell-client-protocol.h"
#include <errno.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

static struct wl_display *display;
static struct wl_compositor *compositor;
static struct wl_shm *shm;
static struct wl_seat *seat;
static struct wl_keyboard *keyboard;
static struct xdg_wm_base *shell;
static struct wl_surface *surface;
static struct xdg_surface *xdg;
static struct xdg_toplevel *top;
struct configuration { bool maximized, fullscreen, activated; int width, height; };
static struct configuration pending, current;
static uint32_t serial, configures, enters, leaves, frames;
static bool focused;
static int server_pid;
static void fail(const char *why) { fprintf(stderr, "%s\n", why); exit(1); }
static bool env_is(const char *key, const char *value) {
    const char *actual = getenv(key); return actual && !strcmp(actual, value);
}
static bool private_ns(const char *path, const char *env) {
    char s[96]; ssize_t n=readlink(path,s,sizeof(s)-1); if(n<=0) return false;
    s[n]=0; return getenv(env) && !env_is(env,s);
}
static void released(void *data, struct wl_buffer *b) { (void)data; wl_buffer_destroy(b); }
static const struct wl_buffer_listener buffer_listener={.release=released};
static void draw(int w, int h) {
    if(w<=0 || h<=0 || w>4096 || h>4096) fail("invalid private output size");
    int bytes=w*h*4, fd=memfd_create("owned-f052-frame",MFD_CLOEXEC);
    if(fd<0 || ftruncate(fd,bytes)<0) fail("cannot allocate owned frame");
    uint32_t *p=mmap(NULL,bytes,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);
    if(p==MAP_FAILED) fail("frame map failed");
    for(int y=0;y<h;++y) for(int x=0;x<w;++x)
        p[y*w+x]=(x>=24 && x<109 && y>=24 && y<67)?0xffd28e3e:0xff1c4874;
    struct wl_shm_pool *pool=wl_shm_create_pool(shm,fd,bytes);
    struct wl_buffer *buffer=wl_shm_pool_create_buffer(pool,0,w,h,w*4,WL_SHM_FORMAT_XRGB8888);
    wl_buffer_add_listener(buffer,&buffer_listener,NULL); wl_shm_pool_destroy(pool);
    munmap(p,bytes); close(fd); wl_surface_attach(surface,buffer,0,0);
    wl_surface_damage(surface,0,0,w,h); wl_surface_commit(surface); ++frames;
}
static void configured(void *d,struct xdg_toplevel *t,int32_t w,int32_t h,struct wl_array *states) {
    (void)d;(void)t;pending=(struct configuration){.width=w>0?w:280,.height=h>0?h:170};
    uint32_t *state; wl_array_for_each(state,states) {
        if(*state==XDG_TOPLEVEL_STATE_MAXIMIZED) pending.maximized=true;
        if(*state==XDG_TOPLEVEL_STATE_FULLSCREEN) pending.fullscreen=true;
        if(*state==XDG_TOPLEVEL_STATE_ACTIVATED) pending.activated=true;
    }
}
static void closed(void *d,struct xdg_toplevel *t) { (void)d;(void)t;fail("unexpected compositor close"); }
static const struct xdg_toplevel_listener top_listener={.configure=configured,.close=closed};
static void ack(void *d,struct xdg_surface *s,uint32_t next) {
    (void)d;xdg_surface_ack_configure(s,next);serial=next;++configures;
    bool resize=!frames || current.width!=pending.width || current.height!=pending.height;
    current=pending; if(resize) draw(current.width,current.height); else wl_surface_commit(surface);
}
static const struct xdg_surface_listener xdg_listener={.configure=ack};
static void ping(void *d,struct xdg_wm_base *s,uint32_t n) { (void)d;xdg_wm_base_pong(s,n); }
static const struct xdg_wm_base_listener shell_listener={.ping=ping};
static void keymap(void *d,struct wl_keyboard *k,uint32_t format,int32_t fd,uint32_t size) { (void)d;(void)k;(void)format;(void)size;close(fd); }
static void enter(void *d,struct wl_keyboard *k,uint32_t n,struct wl_surface *s,struct wl_array *keys) {
    (void)d;(void)k;(void)n;(void)keys;if(s==surface){focused=true;++enters;}
}
static void leave(void *d,struct wl_keyboard *k,uint32_t n,struct wl_surface *s) {
    (void)d;(void)k;(void)n;if(s==surface){focused=false;++leaves;}
}
static void key(void *d,struct wl_keyboard *k,uint32_t n,uint32_t t,uint32_t v,uint32_t state) { (void)d;(void)k;(void)n;(void)t;(void)v;(void)state; }
static void mods(void *d,struct wl_keyboard *k,uint32_t n,uint32_t a,uint32_t b,uint32_t c,uint32_t g) { (void)d;(void)k;(void)n;(void)a;(void)b;(void)c;(void)g; }
static const struct wl_keyboard_listener kb_listener={.keymap=keymap,.enter=enter,.leave=leave,.key=key,.modifiers=mods};
static void caps(void *d,struct wl_seat *s,uint32_t v) {
    (void)d;if((v&WL_SEAT_CAPABILITY_KEYBOARD) && !keyboard) {keyboard=wl_seat_get_keyboard(s);wl_keyboard_add_listener(keyboard,&kb_listener,NULL);}
    if(!(v&WL_SEAT_CAPABILITY_KEYBOARD) && keyboard) fail("private keyboard disappeared");
}
static const struct wl_seat_listener seat_listener={.capabilities=caps};
static void global(void *d,struct wl_registry *r,uint32_t n,const char *iface,uint32_t version) {
    (void)d;(void)version;
    if(!strcmp(iface,"wl_compositor")) compositor=wl_registry_bind(r,n,&wl_compositor_interface,1);
    else if(!strcmp(iface,"wl_shm")) shm=wl_registry_bind(r,n,&wl_shm_interface,1);
    else if(!strcmp(iface,"xdg_wm_base")) {shell=wl_registry_bind(r,n,&xdg_wm_base_interface,1);xdg_wm_base_add_listener(shell,&shell_listener,NULL);}
    else if(!strcmp(iface,"wl_seat")) {if(seat) fail("ambiguous seat");seat=wl_registry_bind(r,n,&wl_seat_interface,1);wl_seat_add_listener(seat,&seat_listener,NULL);}
}
static void removed(void *d,struct wl_registry *r,uint32_t n) { (void)d;(void)r;(void)n; }
static const struct wl_registry_listener registry_listener={.global=global,.global_remove=removed};
static const char *tf(bool v) { return v?"true":"false"; }
static void report(char op) {
    printf("{\"op\":\"%c\",\"pid\":%d,\"compositorPid\":%d,\"surface\":%u,\"toplevel\":%u,\"configureSerial\":%u,\"configures\":%u,\"maximized\":%s,\"fullscreen\":%s,\"activated\":%s,\"keyboardFocused\":%s,\"enters\":%u,\"leaves\":%u,\"frames\":%u,\"width\":%d,\"height\":%d}\n",op,(int)getpid(),server_pid,wl_proxy_get_id((struct wl_proxy*)surface),wl_proxy_get_id((struct wl_proxy*)top),serial,configures,tf(current.maximized),tf(current.fullscreen),tf(current.activated),tf(focused),enters,leaves,frames,current.width,current.height);
    if(fflush(stdout)) fail("receipt failed");
}
int main(void) {
    struct stat self,probe;
    if(!env_is("F052_INFLIGHT_PRIVATE","1") || !env_is("XDG_RUNTIME_DIR","/run/f052") || !env_is("WAYLAND_DISPLAY","wayland-0") || getenv("DISPLAY") || getenv("WAYLAND_SOCKET") || !private_ns("/proc/self/ns/pid","F052_OUTER_PID") || !private_ns("/proc/self/ns/net","F052_OUTER_NET") || !private_ns("/proc/self/ns/mnt","F052_OUTER_MNT") || stat("/proc/self/exe",&self) || stat("/probe/foreground",&probe) || self.st_ino!=probe.st_ino || self.st_dev!=probe.st_dev) return 64;
    display=wl_display_connect(NULL); if(!display) fail("private display not available");
    struct ucred u;socklen_t len=sizeof(u);
    if(getsockopt(wl_display_get_fd(display),SOL_SOCKET,SO_PEERCRED,&u,&len) || u.uid!=getuid() || u.pid<=1) fail("invalid compositor peer");server_pid=u.pid;
    struct wl_registry *reg=wl_display_get_registry(display);wl_registry_add_listener(reg,&registry_listener,NULL);
    if(wl_display_roundtrip(display)<0 || !compositor || !shm || !shell || !seat) fail("missing owned toplevel protocol");
    surface=wl_compositor_create_surface(compositor);xdg=xdg_wm_base_get_xdg_surface(shell,surface);xdg_surface_add_listener(xdg,&xdg_listener,NULL);
    top=xdg_surface_get_toplevel(xdg);xdg_toplevel_add_listener(top,&top_listener,NULL);
    xdg_toplevel_set_app_id(top,"org.gxde.F052.Contrast");xdg_toplevel_set_title(top,"F052 owned state contrast");wl_surface_commit(surface);
    while(!configures) if(wl_display_dispatch(display)<0) fail("initial configure failed");
    if(wl_display_roundtrip(display)<0 || !keyboard) fail("private seat unavailable");report('R');
    for(;;) {
        if(wl_display_dispatch_pending(display)<0) fail("dispatch failed");
        if(wl_display_flush(display)<0 && errno!=EAGAIN) fail("flush failed");
        struct pollfd fds[]={{wl_display_get_fd(display),POLLIN,0},{STDIN_FILENO,POLLIN,0}};
        if(poll(fds,2,-1)<0) { if(errno==EINTR) continue; fail("poll failed"); }
        if(fds[0].revents && (!(fds[0].revents&POLLIN) || wl_display_dispatch(display)<0)) fail("lost compositor");
        if(!fds[1].revents) continue;
        char op;if(read(STDIN_FILENO,&op,1)!=1) return 1;
        switch(op) {
        case 'M':xdg_toplevel_set_maximized(top);break;
        case 'F':xdg_toplevel_set_fullscreen(top,NULL);break;
        case 'X':xdg_toplevel_unset_fullscreen(top);break;
        case 'S':break;
        case 'Q':report(op);return 0;
        default:return 64;
        }
        if(wl_display_roundtrip(display)<0) fail("state roundtrip failed");report(op);
    }
}
