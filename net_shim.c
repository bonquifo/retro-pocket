/*
 * Retro Pocket: keep an emulator's own network play on this computer (Linux).
 *
 * In a room, Dolphin NetPlay, melonDS's local wireless and Azahar's rooms reach
 * the other players only through Retro Pocket, on 127.0.0.1. These emulators
 * listen on every network address, with no setting to change that. Preloaded
 * into one (LD_PRELOAD), this library binds a socket that asks for "every
 * address" on one of the ports in RETRO_POCKET_LOCAL_PORTS (comma-separated) to
 * the loopback address instead, so other devices can't reach it at all.
 * Everything else binds unchanged.
 *
 * It calls the system call directly, so it needs nothing newer than any glibc
 * has (netguard.py builds it, or the Linux build ships it built).
 */
#define _GNU_SOURCE
#include <netinet/in.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <unistd.h>

static int listed(unsigned port)
{
    /* Parsed by hand: glibc 2.38 renames strtoul, which a library built there would then need. */
    const char *list = getenv("RETRO_POCKET_LOCAL_PORTS");
    unsigned long value = 0;
    int digits = 0;
    if (!list)
        return 0;
    for (;; list++) {
        if (*list >= '0' && *list <= '9') {
            if (value <= 65535)
                value = value * 10 + (unsigned long)(*list - '0');
            digits = 1;
        } else if (*list == ',' || *list == '\0') {
            if (digits && value == port)
                return 1;
            if (*list == '\0')
                return 0;
            value = 0;
            digits = 0;
        } else {
            return 0;
        }
    }
}

int bind(int fd, const struct sockaddr *address, socklen_t length)
{
    if (address && address->sa_family == AF_INET && length >= sizeof(struct sockaddr_in)) {
        struct sockaddr_in local;
        memcpy(&local, address, sizeof local);
        if (local.sin_addr.s_addr == htonl(INADDR_ANY) && listed(ntohs(local.sin_port))) {
            local.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            return (int)syscall(SYS_bind, fd, &local, (socklen_t)sizeof local);
        }
    } else if (address && address->sa_family == AF_INET6 && length >= sizeof(struct sockaddr_in6)) {
        struct sockaddr_in6 local;
        memcpy(&local, address, sizeof local);
        if (IN6_IS_ADDR_UNSPECIFIED(&local.sin6_addr) && listed(ntohs(local.sin6_port))) {
            /* ::ffff:127.0.0.1, where Retro Pocket's IPv4 traffic arrives on a dual-stack socket */
            static const unsigned char mapped[16] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xff, 127, 0, 0, 1};
            memcpy(&local.sin6_addr, mapped, sizeof mapped);
            return (int)syscall(SYS_bind, fd, &local, (socklen_t)sizeof local);
        }
    }
    return (int)syscall(SYS_bind, fd, address, length);
}
