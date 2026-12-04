/* Passive observation of the inner compositor's actual wl_display only.
 * Preload this module into labwc, never into a Wayland client. It neither
 * dispatches requests nor changes resources, display state, or client pixels.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <wayland-server-core.h>

#define APP "/probe/gxde-aios-desktop"
#define TRACE_DIRECTORY "/evidence"
#define OWNER(pointer, type, member) ((type *)((char *)(pointer) - offsetof(type, member)))

struct trace_display {
    struct wl_protocol_logger *logger;
    struct wl_listener client_created;
    struct wl_listener destroyed;
    struct wl_list peers;
};

struct trace_peer {
    struct wl_list link;
    struct wl_listener destroyed;
    FILE *file;
    pid_t pid;
    uint64_t serial;
    int failed;
};

/* libwayland-server invokes these callbacks on the compositor event-loop thread. */
static uint64_t connection_serial;

static void
write_string(FILE *file, const char *value)
{
    if (!value) {
        fputs("nil", file);
        return;
    }
    fputc('"', file);
    for (const unsigned char *p = (const unsigned char *)value; *p; ++p) {
        switch (*p) {
        case '"': fputs("\\\"", file); break;
        case '\\': fputs("\\\\", file); break;
        case '\n': fputs("\\n", file); break;
        case '\r': fputs("\\r", file); break;
        case '\t': fputs("\\t", file); break;
        case '\b': fputs("\\b", file); break;
        case '\f': fputs("\\f", file); break;
        default:
            if (*p < 0x20)
                fprintf(file, "\\u%04x", (unsigned int)*p);
            else
                fputc(*p, file);
        }
    }
    fputc('"', file);
}

static void
trace_failed(struct trace_peer *peer, const char *reason)
{
    if (peer->failed)
        return;
    peer->failed = 1;
    /* Terminate any partially formatted message: a replay must reject it. */
    fputs("\n# f053-error ", peer->file);
    write_string(peer->file, reason);
    fputc('\n', peer->file);
    fflush(peer->file);
    fprintf(stderr, "f053 server trace: peer %jd/%" PRIu64 ": %s\n",
            (intmax_t)peer->pid, peer->serial, reason);
}

static int
write_argument(FILE *file, char type, const union wl_argument *argument,
               const struct wl_interface *interface)
{
    switch (type) {
    case 'i':
        fprintf(file, "%" PRId32, argument->i);
        break;
    case 'u':
        fprintf(file, "%" PRIu32, argument->u);
        break;
    case 'f': {
        /* 24.8 is exactly representable with eight decimal places. No locale,
         * floating-point rounding, or truncation of viewport coordinates. */
        int64_t fixed = argument->f;
        uint64_t magnitude = (uint64_t)(fixed < 0 ? -fixed : fixed);
        fprintf(file, "%s%" PRIu64 ".%08" PRIu64,
                fixed < 0 ? "-" : "", magnitude / 256,
                (magnitude % 256) * UINT64_C(390625));
        break;
    }
    case 's':
        write_string(file, argument->s);
        break;
    case 'o': {
        struct wl_resource *resource = (struct wl_resource *)argument->o;
        if (resource)
            fprintf(file, "%s#%" PRIu32, wl_resource_get_class(resource),
                    wl_resource_get_id(resource));
        else
            fputs("nil", file);
        break;
    }
    case 'n':
        /* The protocol logger receives the marshaled numeric .n in BOTH
         * directions, not the resource pointer used by post_event callers. */
        if (argument->n)
            fprintf(file, "new id %s#%" PRIu32,
                    interface ? interface->name : "[unknown]", argument->n);
        else
            fputs("nil", file);
        break;
    case 'a': {
        const struct wl_array *array = argument->a;
        if (!array) {
            fputs("nil", file);
            break;
        }
        const unsigned char *bytes = array->data;
        fprintf(file, "array[%zu]:", array->size);
        for (size_t i = 0; i < array->size; ++i)
            fprintf(file, "%02x", (unsigned int)bytes[i]);
        break;
    }
    case 'h':
        /* This is the server-side descriptor, not an invitation to read it. */
        fprintf(file, "fd %" PRId32, argument->h);
        break;
    default:
        return -1;
    }
    return 0;
}

static void
release_peer(struct trace_peer *peer)
{
    /* Remove the association before resource teardown can emit more callbacks.
     * Only client_created enrolls peers, so a recycled wl_client address cannot
     * inherit a prior file, even during destruction. */
    wl_list_remove(&peer->destroyed.link);
    wl_list_remove(&peer->link);
    if (fclose(peer->file) != 0)
        fprintf(stderr, "f053 server trace: closing peer %jd/%" PRIu64 ": %s\n",
                (intmax_t)peer->pid, peer->serial, strerror(errno));
    free(peer);
}

static void
peer_destroyed(struct wl_listener *listener, void *data)
{
    struct trace_peer *peer = OWNER(listener, struct trace_peer, destroyed);
    (void)data;
    int saved_errno = errno;
    fprintf(peer->file, "# f053-peer-end {\"pid\":%jd,\"serial\":%" PRIu64 "}\n",
            (intmax_t)peer->pid, peer->serial);
    if (fflush(peer->file) != 0 || ferror(peer->file))
        trace_failed(peer, "native peer-end write failed");
    release_peer(peer);
    errno = saved_errno;
}

static void
client_created(struct wl_listener *listener, void *data)
{
    struct trace_display *display = OWNER(listener, struct trace_display, client_created);
    struct wl_client *client = data;
    pid_t pid;
    uid_t uid;
    gid_t gid;
    struct stat expected, actual;
    char executable[64];
    char path[160];
    int saved_errno = errno;

    wl_client_get_credentials(client, &pid, &uid, &gid);
    if (pid <= 0)
        goto done;
    snprintf(executable, sizeof executable, "/proc/%jd/exe", (intmax_t)pid);
    if (stat(APP, &expected) != 0 || stat(executable, &actual) != 0 ||
        !S_ISREG(expected.st_mode) || !S_ISREG(actual.st_mode) ||
        expected.st_dev != actual.st_dev || expected.st_ino != actual.st_ino)
        goto done;
    if (connection_serial == UINT64_MAX) {
        fprintf(stderr, "f053 server trace: connection serial exhausted\n");
        goto done;
    }
    uint64_t serial = ++connection_serial;
    snprintf(path, sizeof path, TRACE_DIRECTORY "/server-%jd-%" PRIu64 ".wire",
             (intmax_t)pid, serial);
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) {
        fprintf(stderr, "f053 server trace: cannot create %s: %s\n", path, strerror(errno));
        goto done;
    }
    FILE *file = fdopen(fd, "w");
    if (!file) {
        int error = errno;
        close(fd);
        fprintf(stderr, "f053 server trace: cannot stream %s: %s\n", path, strerror(error));
        goto done;
    }
    struct trace_peer *peer = calloc(1, sizeof *peer);
    if (!peer) {
        fclose(file);
        fprintf(stderr, "f053 server trace: cannot allocate peer record\n");
        goto done;
    }
    const uint32_t endian_probe = 1;
    fprintf(file, "# f053-peer {\"pid\":%jd,\"serial\":%" PRIu64
            ",\"exeDev\":%ju,\"exeIno\":%ju,\"uid\":%ju,\"gid\":%ju,"
            "\"serverPid\":%jd,\"byteOrder\":\"%s\"}\n",
            (intmax_t)pid, serial, (uintmax_t)actual.st_dev, (uintmax_t)actual.st_ino,
            (uintmax_t)uid, (uintmax_t)gid, (intmax_t)getpid(),
            *(const unsigned char *)&endian_probe ? "little" : "big");
    if (fflush(file) != 0 || ferror(file)) {
        fprintf(stderr, "f053 server trace: cannot write header for %s\n", path);
        fclose(file);
        free(peer);
        goto done;
    }
    peer->file = file;
    peer->pid = pid;
    peer->serial = serial;
    peer->destroyed.notify = peer_destroyed;
    wl_list_insert(display->peers.prev, &peer->link);
    wl_client_add_destroy_listener(client, &peer->destroyed);

done:
    errno = saved_errno;
}

static void
protocol_message(void *data, enum wl_protocol_logger_type direction,
                 const struct wl_protocol_logger_message *message)
{
    (void)data;
    int saved_errno = errno;
    struct wl_client *client = wl_resource_get_client(message->resource);
    struct wl_listener *listener = wl_client_get_destroy_listener(client, peer_destroyed);
    if (!listener)
        goto done;
    struct trace_peer *peer = OWNER(listener, struct trace_peer, destroyed);
    if (peer->failed)
        goto done;
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
        trace_failed(peer, "monotonic timestamp unavailable");
        goto done;
    }
    if (direction != WL_PROTOCOL_LOGGER_REQUEST && direction != WL_PROTOCOL_LOGGER_EVENT) {
        trace_failed(peer, "unknown logger direction");
        goto done;
    }
    /* Match WAYLAND_DEBUG=client arrows, while retaining native server order. */
    fprintf(peer->file, "[%" PRIu64 ".%06ld] %s%s#%" PRIu32 ".%s(",
            (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000,
            now.tv_nsec % 1000000,
            direction == WL_PROTOCOL_LOGGER_REQUEST ? " -> " : "",
            wl_resource_get_class(message->resource), wl_resource_get_id(message->resource),
            message->message->name);
    const char *signature = message->message->signature;
    while (*signature >= '0' && *signature <= '9')
        ++signature;
    for (int i = 0; i < message->arguments_count; ++i) {
        if (*signature == '?')
            ++signature;
        char type = *signature;
        if (!type) {
            trace_failed(peer, "protocol signature has fewer arguments than callback");
            goto done;
        }
        ++signature;
        if (i)
            fputs(", ", peer->file);
        const struct wl_interface *interface = message->message->types ? message->message->types[i] : NULL;
        if (write_argument(peer->file, type, &message->arguments[i], interface) != 0) {
            trace_failed(peer, "unrecognized typed protocol argument");
            goto done;
        }
    }
    if (*signature) {
        trace_failed(peer, "protocol signature has more arguments than callback");
        goto done;
    }
    fputs(")\n", peer->file);
    if (fflush(peer->file) != 0 || ferror(peer->file))
        trace_failed(peer, "protocol trace write failed");

done:
    errno = saved_errno;
}

static void
display_destroyed(struct wl_listener *listener, void *data)
{
    struct trace_display *display = OWNER(listener, struct trace_display, destroyed);
    (void)data;
    int saved_errno = errno;
    wl_protocol_logger_destroy(display->logger);
    wl_list_remove(&display->client_created.link);
    wl_list_remove(&display->destroyed.link);
    while (!wl_list_empty(&display->peers)) {
        struct trace_peer *peer = OWNER(display->peers.next, struct trace_peer, link);
        trace_failed(peer, "wl_display destroyed before its tracked client destruction signal");
        release_peer(peer);
    }
    free(display);
    errno = saved_errno;
}

__attribute__((visibility("default")))
struct wl_display *
wl_display_create(void)
{
    typedef struct wl_display *(*create_function)(void);
    void *symbol = dlsym(RTLD_NEXT, "wl_display_create");
    create_function create;
    _Static_assert(sizeof create == sizeof symbol, "POSIX function pointer representation required");
    memcpy(&create, &symbol, sizeof create);
    if (!create) {
        fprintf(stderr, "f053 server trace: cannot resolve wl_display_create: %s\n", dlerror());
        return NULL;
    }
    struct wl_display *native = create();
    int saved_errno = errno;
    if (!native)
        return NULL;
    struct trace_display *display = calloc(1, sizeof *display);
    if (!display) {
        fprintf(stderr, "f053 server trace: cannot allocate display observer\n");
        goto done;
    }
    wl_list_init(&display->peers);
    display->logger = wl_display_add_protocol_logger(native, protocol_message, display);
    if (!display->logger) {
        fprintf(stderr, "f053 server trace: cannot attach protocol logger\n");
        free(display);
        goto done;
    }
    display->client_created.notify = client_created;
    display->destroyed.notify = display_destroyed;
    wl_display_add_client_created_listener(native, &display->client_created);
    wl_display_add_destroy_listener(native, &display->destroyed);

done:
    errno = saved_errno;
    return native;
}
