#define _DEFAULT_SOURCE
#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <X11/Xlib.h>
#include <X11/extensions/XTest.h>
#include <linux/input-event-codes.h>

static volatile sig_atomic_t stop_requested = 0;

static void on_signal(int sig) {
    (void)sig;
    stop_requested = 1;
}

static void sleep_ms(long long ms) {
    if (ms <= 0) return;
    struct timespec req, rem;
    req.tv_sec = ms / 1000;
    req.tv_nsec = (ms % 1000) * 1000000L;
    /* sleep in short slices so SIGTERM/SIGINT stops playback promptly */
    while (nanosleep(&req, &rem) == -1 && errno == EINTR) {
        if (stop_requested) return;
        req = rem;
    }
}

// Terjemahkan Linux evdev keycode ke X11 keycode (+8 offset XKB)
static int evdev_to_x11_key(int code) {
    return code + 8;
}

// Terjemahkan Linux evdev mouse button ke X11 button index
static int evdev_to_x11_button(int code) {
    switch (code) {
        case BTN_LEFT:   return 1;
        case BTN_MIDDLE: return 2;
        case BTN_RIGHT:  return 3;
        case BTN_SIDE:   return 8;
        case BTN_EXTRA:  return 9;
        default: return 0;
    }
}

int main(int argc, char *argv[]) {
    if (argc < 2) {
        fprintf(stderr, "Usage: %s <macro_file> [speed_multiplier] [max_idle_gap_ms]\n", argv[0]);
        return 2;
    }
    const char *speed_env = getenv("AFK_PLAYBACK_SPEED");
    const char *gap_env = getenv("AFK_PLAYBACK_MAX_GAP_MS");
    double speed = (argc > 2) ? atof(argv[2]) : (speed_env ? atof(speed_env) : 1.0);
    if (speed <= 0.0) speed = 1.0;
    long long max_gap = (argc > 3) ? atoll(argv[3]) : (gap_env ? atoll(gap_env) : 0);
    if (max_gap < 0) max_gap = 0;

    FILE *f = fopen(argv[1], "r");
    if (!f) {
        perror("Gagal membuka file makro");
        return 1;
    }

    Display *dpy = XOpenDisplay(NULL);
    if (!dpy) {
        fprintf(stderr, "Gagal konek ke display: %s\n", getenv("DISPLAY") ? getenv("DISPLAY") : "(unset)");
        fclose(f);
        return 1;
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_signal;
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);

    int min_keycode = 0, max_keycode = 255;
    XDisplayKeycodes(dpy, &min_keycode, &max_keycode);

    char line[256];
    long long last_ms = 0;

    while (!stop_requested && fgets(line, sizeof(line), f)) {
        char type[32];
        if (sscanf(line, "%31s", type) != 1) continue;

        if (strcmp(type, "EV_KEY") == 0) {
            int code, value;
            long long ms;
            if (sscanf(line, "%*s %d %d %lld", &code, &value, &ms) == 3) {
                long long gap = ms - last_ms;
                if (max_gap > 0 && gap > max_gap) gap = max_gap;
                long long delta = (long long)(gap / speed);
                if (delta > 0) sleep_ms(delta);
                last_ms = ms;
                if (stop_requested) break;

                if (code >= BTN_MISC && code <= BTN_TASK) {
                    // Event Mouse Button
                    int xbtn = evdev_to_x11_button(code);
                    if (xbtn > 0) {
                        XTestFakeButtonEvent(dpy, xbtn, (value == 1) ? True : False, CurrentTime);
                        XFlush(dpy);
                    }
                } else {
                    // Event Keyboard Key
                    int xkey = evdev_to_x11_key(code);
                    if (xkey >= min_keycode && xkey <= max_keycode) {
                        XTestFakeKeyEvent(dpy, xkey, (value == 1) ? True : False, CurrentTime);
                        XFlush(dpy);
                    }
                }
            }
        } else if (strcmp(type, "EV_REL") == 0) {
            int code, value;
            long long ms;
            if (sscanf(line, "%*s %d %d %lld", &code, &value, &ms) == 3) {
                long long gap = ms - last_ms;
                if (max_gap > 0 && gap > max_gap) gap = max_gap;
                long long delta = (long long)(gap / speed);
                if (delta > 0) sleep_ms(delta);
                last_ms = ms;
                if (stop_requested) break;

                if (code == REL_X) {
                    XTestFakeRelativeMotionEvent(dpy, value, 0, CurrentTime);
                    XFlush(dpy);
                } else if (code == REL_Y) {
                    XTestFakeRelativeMotionEvent(dpy, 0, value, CurrentTime);
                    XFlush(dpy);
                } else if (code == REL_WHEEL) {
                    int btn = (value > 0) ? 4 : 5; // Scroll Wheel Up / Down
                    int count = value < 0 ? -value : value;
                    for (int i = 0; i < count; i++) {
                        XTestFakeButtonEvent(dpy, btn, True, CurrentTime);
                        XTestFakeButtonEvent(dpy, btn, False, CurrentTime);
                    }
                    XFlush(dpy);
                }
            }
        }
    }

    XCloseDisplay(dpy);
    fclose(f);
    return stop_requested ? 130 : 0;
}
