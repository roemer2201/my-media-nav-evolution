/* SPDX-License-Identifier: GPL-2.0-only
 * One CE pointer. The centre 640x480 belongs to the engine.
 */
#ifndef CE_PLAY_TOUCH_H
#define CE_PLAY_TOUCH_H

enum action {
    IDLE, FORWARD, TURN_LEFT, TURN_RIGHT, BACKWARD, STEP_LEFT, STEP_RIGHT,
    LEAVE, RESTART, WEAPON, USE, FIRE, RUN
};

struct pointer {
    enum action down;
    int pending;
};

static enum action hit(unsigned x, unsigned y)
{
    if (x >= 800 || y >= 480 || (x >= 80 && x < 720)) return IDLE;
    return (x < 80 ? FORWARD : LEAVE) + y / 80;
}

static void press(struct pointer *p, enum action a)
{
    p->down = a;
    p->pending = 1;
}

static void cancel(struct pointer *p)
{
    p->down = IDLE;
    p->pending = 0;
}

/* Called once per game tic. A down/up pair in one pump still gets a tic.
 * Closing, changing weapons and restarting require a matching release.
 */
static enum action sample(struct pointer *p)
{
    if (p->down == LEAVE || p->down == RESTART || p->down == WEAPON)
        return IDLE;
    p->pending = 0;
    return p->down;
}

static enum action release(struct pointer *p, enum action a)
{
    int tapped = p->down == a && p->pending;
    cancel(p);
    return tapped ? a : IDLE;
}

#endif
