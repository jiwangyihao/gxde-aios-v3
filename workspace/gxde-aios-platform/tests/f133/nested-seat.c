#define _POSIX_C_SOURCE 200809L
#ifndef WLR_USE_UNSTABLE
#define WLR_USE_UNSTABLE
#endif
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <math.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <wayland-server-core.h>
#include <wayland-server-protocol.h>
#include <wlr/backend/headless.h>
#include <wlr/render/allocator.h>
#include <wlr/render/pixman.h>
#include <wlr/types/wlr_compositor.h>
#include <wlr/types/wlr_output.h>
#include <wlr/types/wlr_pointer_constraints_v1.h>
#include <wlr/types/wlr_presentation_time.h>
#include <wlr/types/wlr_scene.h>
#include <wlr/types/wlr_seat.h>
#include <wlr/types/wlr_single_pixel_buffer_v1.h>
#include <wlr/types/wlr_subcompositor.h>
#include <wlr/types/wlr_viewporter.h>
#include <wlr/types/wlr_xdg_shell.h>
#include <wlr/util/log.h>

#define WIDTH 1664
#define HEIGHT 960
#define KWIN "/kwin/usr/bin/kwin_wayland"

struct parent {
    struct wl_display *display;
    struct wlr_output *output;
    struct wlr_scene_output *scene_output;
    struct wlr_scene *scene;
    struct wlr_seat *seat;
    struct wl_client *client;
    struct wlr_xdg_toplevel *toplevel;
    pid_t kwin_pid;
    struct wl_listener client_created, client_destroy, new_toplevel, new_popup;
    struct wl_listener map, unmap, commit, destroy, fullscreen, maximize, frame;
    bool ready, quitting;
    int32_t contact;
    uint64_t wire_index, touch_events, touch_frames;
    char command[192];
    size_t command_len;
};

static _Noreturn void fail(const char *format, ...) {
    va_list args;
    va_start(args, format);
    fputs("f133-parent: ", stderr);
    vfprintf(stderr, format, args);
    va_end(args);
    fputc('\n', stderr);
    exit(EXIT_FAILURE);
}

static void line_end(void) {
    if (putchar('\n') == EOF || fflush(stdout) == EOF || ferror(stdout)) {
        fail("stdout failed: %s", strerror(errno));
    }
}

static bool env_is(const char *name, const char *value) {
    const char *actual = getenv(name);
    return actual && strcmp(actual, value) == 0;
}

static bool env_empty(const char *name) {
    const char *value = getenv(name);
    return !value || !*value;
}

static bool different_namespace(const char *name, const char *path) {
    char current[128];
    const char *outer = getenv(name);
    ssize_t n = readlink(path, current, sizeof(current) - 1);
    if (!outer || !*outer || n <= 0 || n >= (ssize_t)sizeof(current) - 1) {
        return false;
    }
    current[n] = '\0';
    return strcmp(outer, current) != 0;
}

static bool same_executable(pid_t pid, const char *path) {
    char proc[64];
    struct stat actual, expected;
    snprintf(proc, sizeof(proc), "/proc/%ld/exe", (long)pid);
    return stat(proc, &actual) == 0 && stat(path, &expected) == 0 &&
        S_ISREG(expected.st_mode) && actual.st_dev == expected.st_dev &&
        actual.st_ino == expected.st_ino;
}

static void require_isolation(void) {
    const char *bus = getenv("DBUS_SESSION_BUS_ADDRESS");
    if (!env_is("HOME", "/tmp/f135-home") ||
            !env_is("XDG_RUNTIME_DIR", "/run/f135") ||
            !env_is("XDG_CURRENT_DESKTOP", "W5-F135") ||
            !bus || strncmp(bus, "unix:", 5) != 0 || !bus[5] || strchr(bus, ';') ||
            !different_namespace("F135_OUTER_PID", "/proc/self/ns/pid") ||
            !different_namespace("F135_OUTER_NET", "/proc/self/ns/net") ||
            !env_empty("DISPLAY") || !env_empty("WAYLAND_DISPLAY") ||
            !env_empty("WAYLAND_SOCKET") || !env_empty("SOCKET") ||
            !same_executable(getpid(), "/w5/parent") ||
            isatty(STDIN_FILENO) || isatty(STDOUT_FILENO)) {
        fail("refusing execution outside the private F135 namespaces and /w5/parent");
    }
    const char *devices[] = {"/dev/input", "/dev/uinput", "/dev/uhid", "/dev/dri"};
    for (size_t i = 0; i < sizeof(devices) / sizeof(devices[0]); ++i) {
        struct stat st;
        if (lstat(devices[i], &st) == 0 || errno != ENOENT) {
            fail("device path must be absent: %s", devices[i]);
        }
    }
}

static void client_destroyed(struct wl_listener *listener, void *data) {
    (void)data;
    struct parent *p = wl_container_of(listener, p, client_destroy);
    if (!p->quitting) {
        fail("verified KWin peer disconnected before Q");
    }
    wl_list_remove(&p->client_destroy.link);
    p->client = NULL;
    wl_display_terminate(p->display);
}

static void client_created(struct wl_listener *listener, void *data) {
    struct parent *p = wl_container_of(listener, p, client_created);
    struct wl_client *client = data;
    pid_t pid;
    uid_t uid;
    gid_t gid;
    wl_client_get_credentials(client, &pid, &uid, &gid);
    if (p->client || pid <= 0 || pid == getpid() || uid != getuid() ||
            gid != getgid() || !same_executable(pid, KWIN)) {
        fail("refusing unverified or additional client pid=%ld uid=%lu gid=%lu",
            (long)pid, (unsigned long)uid, (unsigned long)gid);
    }
    p->client = client;
    p->kwin_pid = pid;
    p->client_destroy.notify = client_destroyed;
    wl_client_add_destroy_listener(client, &p->client_destroy);
}

static uint32_t object_id(const union wl_argument *arg) {
    return arg->o ? wl_resource_get_id((struct wl_resource *)arg->o) : 0;
}

static void wire_record(void *data, enum wl_protocol_logger_type direction,
        const struct wl_protocol_logger_message *message) {
    struct parent *p = data;
    if (wl_resource_get_client(message->resource) != p->client) {
        return;
    }
    const char *interface = wl_resource_get_class(message->resource);
    const char *method = message->message->name;
    const union wl_argument *a = message->arguments;
    if (direction == WL_PROTOCOL_LOGGER_REQUEST &&
            strcmp(interface, "wl_seat") == 0 && strcmp(method, "get_touch") == 0) {
        /* The idle frame runs after the request has created the wl_touch. */
        wlr_output_schedule_frame(p->output);
        return;
    }
    bool touch = strcmp(interface, "wl_touch") == 0;
    bool enter = strcmp(interface, "wl_surface") == 0 && strcmp(method, "enter") == 0;
    if (direction != WL_PROTOCOL_LOGGER_EVENT || (!touch && !enter)) {
        return;
    }
    printf("{\"e\":\"wire\",\"i\":%" PRIu64 ",\"pid\":%ld,\"peerPid\":%ld,"
        "\"peer\":\"kwin\",\"dir\":\"event\",\"interface\":\"%s\",\"method\":\"%s\","
        "\"object\":%" PRIu32,
        p->wire_index++, (long)getpid(), (long)p->kwin_pid, interface, method,
        wl_resource_get_id(message->resource));
    if (enter) {
        printf(",\"output\":%" PRIu32, object_id(&a[0]));
    } else if (strcmp(method, "down") == 0) {
        printf(",\"serial\":%" PRIu32 ",\"time\":%" PRIu32 ",\"surface\":%" PRIu32
            ",\"contact\":%" PRId32 ",\"x\":%.8f,\"y\":%.8f",
            a[0].u, a[1].u, object_id(&a[2]), a[3].i,
            wl_fixed_to_double(a[4].f), wl_fixed_to_double(a[5].f));
    } else if (strcmp(method, "up") == 0) {
        printf(",\"serial\":%" PRIu32 ",\"time\":%" PRIu32 ",\"contact\":%" PRId32,
            a[0].u, a[1].u, a[2].i);
    } else if (strcmp(method, "motion") == 0) {
        printf(",\"time\":%" PRIu32 ",\"contact\":%" PRId32 ",\"x\":%.8f,\"y\":%.8f",
            a[0].u, a[1].i, wl_fixed_to_double(a[2].f), wl_fixed_to_double(a[3].f));
    } else if (strcmp(method, "shape") == 0) {
        printf(",\"contact\":%" PRId32 ",\"major\":%.8f,\"minor\":%.8f",
            a[0].i, wl_fixed_to_double(a[1].f), wl_fixed_to_double(a[2].f));
    } else if (strcmp(method, "orientation") == 0) {
        printf(",\"contact\":%" PRId32 ",\"orientation\":%.8f",
            a[0].i, wl_fixed_to_double(a[1].f));
    }
    if (touch) {
        if (strcmp(method, "frame") == 0) {
            ++p->touch_frames;
        } else {
            ++p->touch_events;
        }
    }
    /* cancel/frame have no serial or contact arguments on the wire. */
    putchar('}');
    line_end();
}

struct origin_offset {
    struct wlr_surface *surface;
    int x, y;
    bool found;
};

static void locate_origin(struct wlr_surface *surface, int x, int y, void *data) {
    struct origin_offset *origin = data;
    if (surface == origin->surface) {
        origin->found = true;
        origin->x = x;
        origin->y = y;
    }
}

static void require_surface(struct parent *p) {
    if (!p->client || !p->toplevel || !p->toplevel->base->surface->mapped) {
        fail("KWin input surface is not mapped");
    }
    struct wlr_surface *surface = p->toplevel->base->surface;
    const struct wlr_box *geometry = &p->toplevel->base->geometry;
    if (wl_resource_get_client(surface->resource) != p->client ||
            surface->current.width != WIDTH || surface->current.height != HEIGHT ||
            geometry->x != 0 || geometry->y != 0 ||
            geometry->width != WIDTH || geometry->height != HEIGHT ||
            !wlr_surface_has_buffer(surface)) {
        fail("expected mapped %dx%d KWin input surface; surface=%dx%d geometry=%d,%d %dx%d",
            WIDTH, HEIGHT, surface->current.width, surface->current.height,
            geometry->x, geometry->y, geometry->width, geometry->height);
    }
}

static void configure(struct parent *p) {
    if (p->toplevel->base->initialized) {
        wlr_xdg_toplevel_set_size(p->toplevel, WIDTH, HEIGHT);
        wlr_xdg_toplevel_set_activated(p->toplevel, true);
        wlr_xdg_toplevel_set_fullscreen(p->toplevel, true);
    }
}

static void surface_mapped(struct wl_listener *listener, void *data) {
    (void)data;
    struct parent *p = wl_container_of(listener, p, map);
    require_surface(p);
}

static void surface_unmapped(struct wl_listener *listener, void *data) {
    (void)data;
    struct parent *p = wl_container_of(listener, p, unmap);
    if (!p->quitting) {
        fail("KWin input surface unmapped before Q");
    }
}

static void surface_committed(struct wl_listener *listener, void *data) {
    (void)data;
    struct parent *p = wl_container_of(listener, p, commit);
    if (p->toplevel->base->initial_commit) {
        configure(p);
    }
    if (p->toplevel->base->surface->mapped) {
        require_surface(p);
    }
}

static void request_fullscreen(struct wl_listener *listener, void *data) {
    (void)data;
    struct parent *p = wl_container_of(listener, p, fullscreen);
    configure(p);
}

static void request_maximize(struct wl_listener *listener, void *data) {
    (void)data;
    struct parent *p = wl_container_of(listener, p, maximize);
    configure(p);
}

static void toplevel_destroyed(struct wl_listener *listener, void *data) {
    (void)data;
    struct parent *p = wl_container_of(listener, p, destroy);
    if (!p->quitting) {
        fail("KWin toplevel destroyed before Q");
    }
    wl_list_remove(&p->map.link);
    wl_list_remove(&p->unmap.link);
    wl_list_remove(&p->commit.link);
    wl_list_remove(&p->destroy.link);
    wl_list_remove(&p->fullscreen.link);
    wl_list_remove(&p->maximize.link);
    p->toplevel = NULL;
}

static void new_toplevel(struct wl_listener *listener, void *data) {
    struct parent *p = wl_container_of(listener, p, new_toplevel);
    struct wlr_xdg_toplevel *toplevel = data;
    if (p->toplevel || wl_resource_get_client(toplevel->resource) != p->client) {
        fail("refusing additional or unverified xdg_toplevel");
    }
    p->toplevel = toplevel;
    if (!wlr_scene_xdg_surface_create(&p->scene->tree, toplevel->base)) {
        fail("cannot create KWin scene surface");
    }
    p->map.notify = surface_mapped;
    wl_signal_add(&toplevel->base->surface->events.map, &p->map);
    p->unmap.notify = surface_unmapped;
    wl_signal_add(&toplevel->base->surface->events.unmap, &p->unmap);
    p->commit.notify = surface_committed;
    wl_signal_add(&toplevel->base->surface->events.commit, &p->commit);
    p->destroy.notify = toplevel_destroyed;
    wl_signal_add(&toplevel->events.destroy, &p->destroy);
    p->fullscreen.notify = request_fullscreen;
    wl_signal_add(&toplevel->events.request_fullscreen, &p->fullscreen);
    p->maximize.notify = request_maximize;
    wl_signal_add(&toplevel->events.request_maximize, &p->maximize);
}

static void new_popup(struct wl_listener *listener, void *data) {
    (void)listener;
    (void)data;
    fail("xdg_popup is not permitted on the single-surface parent");
}

static void output_frame(struct wl_listener *listener, void *data) {
    (void)data;
    struct parent *p = wl_container_of(listener, p, frame);
    if (!wlr_scene_output_commit(p->scene_output, NULL)) {
        fail("pixman scene render/commit failed");
    }
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) < 0) {
        fail("monotonic clock failed: %s", strerror(errno));
    }
    wlr_scene_output_send_frame_done(p->scene_output, &now);
    if (!p->ready && p->toplevel && p->toplevel->base->surface->mapped &&
            wlr_surface_accepts_touch(p->toplevel->base->surface, p->seat)) {
        require_surface(p);
        p->ready = true;
        wl_display_flush_clients(p->display);
        printf("{\"e\":\"ready\",\"width\":%d,\"height\":%d,\"pid\":%ld,\"parentPid\":%ld}",
            WIDTH, HEIGHT, (long)p->kwin_pid, (long)getpid());
        line_end();
    }
}

static double coordinate(const char *text, int bound) {
    char *end;
    errno = 0;
    double value = strtod(text, &end);
    if (errno || end == text || *end || !isfinite(value) || value < 0 || value >= bound ||
            wl_fixed_to_double(wl_fixed_from_double(value)) >= bound) {
        fail("invalid in-surface coordinate: %s", text);
    }
    return value;
}

static void command(struct parent *p) {
    char *args[4], *save = NULL;
    size_t count = 0;
    for (char *word = strtok_r(p->command, " \t\r", &save); word;
            word = strtok_r(NULL, " \t\r", &save)) {
        if (count == sizeof(args) / sizeof(args[0])) {
            fail("too many command arguments");
        }
        args[count++] = word;
    }
    if (!count || strlen(args[0]) != 1) {
        fail("expected D id x y, M id x y, U id, C id, or Q");
    }
    char op = args[0][0];
    if (op == 'Q' && count == 1) {
        p->quitting = true;
        fputs("{\"e\":\"ack\",\"op\":\"Q\"}", stdout);
        line_end();
        if (!p->client) wl_display_terminate(p->display);
        return;
    }
    bool position = op == 'D' || op == 'M';
    if ((!position && op != 'U' && op != 'C') || count != (position ? 4u : 2u)) {
        fail("malformed command %c", op);
    }
    char *end;
    errno = 0;
    long parsed = strtol(args[1], &end, 10);
    if (errno || end == args[1] || *end || parsed < 0 || parsed > INT32_MAX) {
        fail("invalid contact id: %s", args[1]);
    }
    int32_t id = (int32_t)parsed;
    double x = position ? coordinate(args[2], WIDTH) : 0;
    double y = position ? coordinate(args[3], HEIGHT) : 0;
    if (!p->ready || !same_executable(p->kwin_pid, KWIN)) {
        fail("touch command requires the ready, verified KWin peer");
    }
    require_surface(p);
    if ((op == 'D' && p->contact != -1) || (op != 'D' && p->contact != id)) {
        fail("%c id=%" PRId32 " is invalid with live contact=%" PRId32, op, id, p->contact);
    }
    struct wlr_seat_client *client = wlr_seat_client_for_wl_client(p->seat, p->client);
    if (!client || wl_list_empty(&client->touches) || wlr_seat_touch_has_grab(p->seat) ||
            wlr_seat_touch_num_points(p->seat) != (p->contact == -1 ? 0 : 1)) {
        fail("unexpected parent seat binding, grab, or contact state");
    }
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) < 0) {
        fail("monotonic clock failed: %s", strerror(errno));
    }
    uint32_t time = (uint32_t)((uint64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000);
    uint32_t serial = 0;
    uint64_t events = p->touch_events, frames = p->touch_frames;
    struct wlr_surface *surface = p->toplevel->base->surface;
    switch (op) {
    case 'D': {
        double sx, sy;
        struct wlr_surface *hit = wlr_surface_surface_at(surface, x, y, &sx, &sy);
        if (!hit || wl_resource_get_client(hit->resource) != p->client ||
                !wlr_surface_accepts_touch(hit, p->seat)) {
            fail("point is not on a touch-capable surface of the verified KWin client");
        }
        serial = wlr_seat_touch_notify_down(p->seat, hit, time, id, sx, sy);
        p->contact = id;
        break;
    }
    case 'M': {
        struct wlr_touch_point *point = wlr_seat_touch_get_point(p->seat, id);
        struct origin_offset origin = {.surface = point ? point->surface : NULL};
        wlr_surface_for_each_surface(surface, locate_origin, &origin);
        if (!origin.found || wl_resource_get_client(origin.surface->resource) != p->client) {
            fail("original touch surface is no longer mapped by the verified client");
        }
        wlr_seat_touch_notify_motion(p->seat, time, id, x - origin.x, y - origin.y);
    }
        break;
    case 'U':
        serial = wlr_seat_touch_notify_up(p->seat, time, id);
        p->contact = -1;
        break;
    case 'C':
        wlr_seat_touch_notify_cancel(p->seat, client);
        p->contact = -1;
        break;
    }
    /* Stock cancel clears the points without setting needs_touch_frame. */
    wlr_seat_touch_notify_frame(p->seat);
    if (((op == 'D' || op == 'U') && !serial) || p->touch_events == events ||
            (op != 'C' && p->touch_frames == frames) ||
            wlr_seat_touch_num_points(p->seat) != (p->contact == -1 ? 0 : 1)) {
        fail("touch %c did not produce its expected wire event/contact state", op);
    }
    wl_display_flush_clients(p->display);
    printf("{\"e\":\"ack\",\"op\":\"%c\",\"id\":%" PRId32 ",\"wireFrames\":%" PRIu64,
        op, id, p->touch_frames - frames);
    if (serial) {
        printf(",\"serial\":%" PRIu32, serial);
    }
    putchar('}');
    line_end();
}

static int stdin_ready(int fd, uint32_t mask, void *data) {
    struct parent *p = data;
    if (mask & WL_EVENT_ERROR) {
        fail("stdin event source failed");
    }
    char bytes[256];
    for (;;) {
        ssize_t n = read(fd, bytes, sizeof(bytes));
        if (n < 0) {
            if (errno == EINTR) {
                continue;
            }
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                return 0;
            }
            fail("stdin read failed: %s", strerror(errno));
        }
        if (n == 0) {
            fail("stdin closed before Q");
        }
        for (ssize_t i = 0; i < n; ++i) {
            if (bytes[i] == '\n') {
                p->command[p->command_len] = '\0';
                command(p);
                p->command_len = 0;
                if (p->quitting) {
                    return 0;
                }
            } else {
                if (bytes[i] == '\0' || p->command_len == sizeof(p->command) - 1) {
                    fail("NUL or oversized stdin command");
                }
                p->command[p->command_len++] = bytes[i];
            }
        }
    }
}

int main(int argc, char **argv) {
    (void)argv;
    if (argc != 1) {
        fail("no arguments accepted; use the private stdin command pipe");
    }
    require_isolation();
    signal(SIGPIPE, SIG_IGN);
    setvbuf(stdout, NULL, _IOLBF, 0);
    wlr_log_init(WLR_ERROR, NULL);
    struct parent p = {.contact = -1};
    p.display = wl_display_create();
    if (!p.display) {
        fail("cannot create Wayland display");
    }
    struct wl_event_loop *loop = wl_display_get_event_loop(p.display);
    struct wlr_backend *backend = wlr_headless_backend_create(loop);
    struct wlr_renderer *renderer = wlr_pixman_renderer_create();
    if (!backend || !renderer) {
        fail("cannot create headless backend/pixman renderer");
    }
    struct wlr_allocator *allocator = wlr_allocator_autocreate(backend, renderer);
    if (!allocator || !wlr_renderer_init_wl_shm(renderer, p.display)) {
        fail("cannot create shared-memory allocator/globals");
    }
    /* Deliberately no data-device manager: all DnD belongs to stock inner KWin. */
    if (!wlr_compositor_create(p.display, 6, renderer) ||
            !wlr_subcompositor_create(p.display) ||
            !wlr_viewporter_create(p.display) ||
            !wlr_single_pixel_buffer_manager_v1_create(p.display) ||
            !wlr_pointer_constraints_v1_create(p.display) ||
            !wlr_presentation_create(p.display, backend, 1)) {
        fail("cannot create parent protocol globals");
    }
    p.scene = wlr_scene_create();
    p.seat = wlr_seat_create(p.display, "f133-touch");
    struct wlr_xdg_shell *shell = wlr_xdg_shell_create(p.display, 3);
    if (!p.scene || !p.seat || !shell) {
        fail("cannot create scene, seat, or xdg shell");
    }
    wlr_seat_set_capabilities(p.seat, WL_SEAT_CAPABILITY_TOUCH);
    p.client_created.notify = client_created;
    wl_display_add_client_created_listener(p.display, &p.client_created);
    p.new_toplevel.notify = new_toplevel;
    wl_signal_add(&shell->events.new_toplevel, &p.new_toplevel);
    p.new_popup.notify = new_popup;
    wl_signal_add(&shell->events.new_popup, &p.new_popup);
    struct wl_protocol_logger *logger = wl_display_add_protocol_logger(p.display, wire_record, &p);
    if (!logger) {
        fail("cannot install libwayland wire logger");
    }
    p.output = wlr_headless_add_output(backend, WIDTH, HEIGHT);
    if (!p.output || !wlr_output_init_render(p.output, allocator, renderer)) {
        fail("cannot initialize headless output rendering");
    }
    /* Prevent a single fullscreen client from bypassing real pixman rendering. */
    wlr_output_lock_attach_render(p.output, true);
    struct wlr_output_state state;
    wlr_output_state_init(&state);
    wlr_output_state_set_custom_mode(&state, WIDTH, HEIGHT, 60000);
    wlr_output_state_set_enabled(&state, true);
    bool committed = wlr_output_commit_state(p.output, &state);
    wlr_output_state_finish(&state);
    if (!committed) {
        fail("cannot enable fixed %dx%d output", WIDTH, HEIGHT);
    }
    wlr_output_create_global(p.output, p.display);
    p.scene_output = wlr_scene_output_create(p.scene, p.output);
    if (!p.scene_output) {
        fail("cannot create scene output");
    }
    p.frame.notify = output_frame;
    wl_signal_add(&p.output->events.frame, &p.frame);
    int flags = fcntl(STDIN_FILENO, F_GETFL);
    if (flags < 0 || fcntl(STDIN_FILENO, F_SETFL, flags | O_NONBLOCK) < 0) {
        fail("cannot make stdin nonblocking: %s", strerror(errno));
    }
    struct wl_event_source *input = wl_event_loop_add_fd(loop, STDIN_FILENO,
        WL_EVENT_READABLE, stdin_ready, &p);
    if (!input || wl_display_add_socket(p.display, "f133-parent") < 0 ||
            !wlr_backend_start(backend)) {
        fail("cannot start private socket/backend/command source");
    }
    fputs("{\"e\":\"listening\"}", stdout);
    line_end();
    wl_display_run(p.display);
    wl_event_source_remove(input);
    wl_list_remove(&p.client_created.link);
    wl_display_destroy_clients(p.display);
    wl_protocol_logger_destroy(logger);
    wl_list_remove(&p.new_toplevel.link);
    wl_list_remove(&p.new_popup.link);
    wl_list_remove(&p.frame.link);
    wlr_scene_node_destroy(&p.scene->tree.node);
    wlr_backend_destroy(backend);
    wlr_allocator_destroy(allocator);
    wlr_renderer_destroy(renderer);
    wl_display_destroy(p.display);
    return EXIT_SUCCESS;
}
