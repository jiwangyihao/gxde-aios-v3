/* One absolute pointer in the F132 bwrap namespace. No user/session display selection. */
#define _GNU_SOURCE
#include "f132-pointer-client.h"
#include <wayland-client.h>
#include <linux/input-event-codes.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

static bool env_is(const char *key, const char *value) {
    const char *s = getenv(key); return !strcmp(s ? s : "", value);
}
static bool different_ns(const char *key, const char *path) {
    char buf[96]; const char *outer = getenv(key); ssize_t n = readlink(path, buf, sizeof(buf)-1);
    if (!outer || !*outer || n < 1 || n >= (ssize_t)sizeof(buf)-1) return false;
    buf[n] = 0; return strcmp(outer, buf) != 0;
}
static struct wl_display *private_display(void) {
    if (!env_is("HOME","/tmp/f132-home") || !env_is("XDG_RUNTIME_DIR","/run/f132") ||
        !env_is("XDG_CURRENT_DESKTOP","W5-F132") || !env_is("WAYLAND_DISPLAY","wayland-0") ||
        !env_is("DISPLAY","") || !env_is("WAYLAND_SOCKET","") || !env_is("WLR_BACKENDS","headless") ||
        !getenv("DBUS_SESSION_BUS_ADDRESS") || strncmp(getenv("DBUS_SESSION_BUS_ADDRESS"),"unix:",5) ||
        !different_ns("F132_OUTER_PID","/proc/self/ns/pid") || !different_ns("F132_OUTER_NET","/proc/self/ns/net")) return NULL;
    const struct sockaddr_un addr = {.sun_family=AF_UNIX, .sun_path="/run/f132/wayland-0"};
    const int fd=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0); if(fd<0) return NULL;
    struct ucred peer; socklen_t len=sizeof(peer); char path[64]; struct stat expected,actual;
    if (connect(fd,(const struct sockaddr *)&addr,sizeof(addr)) || getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&peer,&len) ||
        len!=sizeof(peer) || peer.uid!=getuid() || peer.pid<=1 || snprintf(path,sizeof(path),"/proc/%d/exe",peer.pid)<1 ||
        stat(path,&actual) || stat("/pkg/usr/bin/labwc",&expected) || expected.st_dev!=actual.st_dev || expected.st_ino!=actual.st_ino) {
        close(fd); return NULL;
    }
    return wl_display_connect_to_fd(fd);
}
struct device {
    struct wl_seat *seat;
    struct zwlr_virtual_pointer_manager_v1 *manager;
    uint32_t seat_name, manager_name;
    bool invalid;
};
static void global(void *data,struct wl_registry *r,uint32_t name,const char *type,uint32_t v) {
    struct device *d=data;
    if (!strcmp(type,wl_seat_interface.name)) {
        if(d->seat || !v) {d->invalid=true; return;}
        d->seat=wl_registry_bind(r,name,&wl_seat_interface,1); d->seat_name=name;
    } else if (!strcmp(type,zwlr_virtual_pointer_manager_v1_interface.name)) {
        if(d->manager || !v) {d->invalid=true; return;}
        d->manager=wl_registry_bind(r,name,&zwlr_virtual_pointer_manager_v1_interface,1);d->manager_name=name;
    }
}
static void removed(void *data,struct wl_registry *r,uint32_t name) {
    (void)r; struct device *d=data; if(name==d->seat_name || name==d->manager_name) d->invalid=true;
}
static bool coordinates(const char *s,uint32_t a[4]) {
    for(int i=0;i<4;i++) {
        if(*s++!=' ' || *s<'0' || *s>'9') return false;
        errno=0;char *end=NULL;unsigned long n=strtoul(s,&end,10);
        if(errno || n>2560) return false; a[i]=(uint32_t)n;s=end;
    }
    return !*s && (a[2]==1920 || a[2]==2560) && a[3]==720 && a[0]<a[2] && a[1]<a[3] &&
           (a[2]!=1920 || a[0]<1280 || a[1]<360);
}
int main(void) {
    struct wl_display *display=private_display(); if(!display){fputs("not the isolated F132 compositor\n",stderr);return 64;}
    struct device d={0};struct wl_registry *registry=wl_display_get_registry(display);
    const struct wl_registry_listener listener={global,removed};wl_registry_add_listener(registry,&listener,&d);
    if(wl_display_roundtrip(display)<0 || !d.seat || !d.manager || d.invalid) return 65;
    struct zwlr_virtual_pointer_v1 *p=zwlr_virtual_pointer_manager_v1_create_virtual_pointer(d.manager,d.seat);
    if(!p || wl_display_roundtrip(display)<0 || d.invalid) return 66;
    bool held=false, positioned=false;int rc=1;char buf[96];
    while(fgets(buf,sizeof(buf),stdin)) {
        const size_t n=strlen(buf);if(n<2 || buf[n-1]!='\n')break;buf[n-1]=0;
        const char op=buf[0];struct timespec ts;if(clock_gettime(CLOCK_MONOTONIC,&ts))break;
        const uint32_t ms=(uint32_t)((uint64_t)ts.tv_sec*1000+ts.tv_nsec/1000000);
        if(op=='M'){
            uint32_t a[4];if(!coordinates(buf+1,a))break;
            zwlr_virtual_pointer_v1_motion_absolute(p,ms,a[0],a[1],a[2],a[3]);positioned=true;
        }else if(op=='D' && !buf[1] && positioned && !held){
            zwlr_virtual_pointer_v1_button(p,ms,BTN_LEFT,WL_POINTER_BUTTON_STATE_PRESSED);held=true;
        }else if(op=='U' && !buf[1] && held){
            zwlr_virtual_pointer_v1_button(p,ms,BTN_LEFT,WL_POINTER_BUTTON_STATE_RELEASED);held=false;
        }else if(op!='Q' || buf[1] || held) break;
        if(op!='Q') zwlr_virtual_pointer_v1_frame(p);
        if(wl_display_roundtrip(display)<0 || d.invalid)break;
        printf("{\"ok\":true,\"op\":\"%c\",\"held\":%s}\n",op,held?"true":"false"); if(fflush(stdout))break;
        if(op=='Q'){rc=0;break;}
    }
    if(rc) fputs("invalid private pointer transaction or connection lost\n",stderr);
    zwlr_virtual_pointer_v1_destroy(p);zwlr_virtual_pointer_manager_v1_destroy(d.manager);wl_seat_destroy(d.seat);
    wl_registry_destroy(registry);wl_display_flush(display);wl_display_disconnect(display);return rc;
}
