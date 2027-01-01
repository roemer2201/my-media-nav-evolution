/* SPDX-License-Identifier: GPL-2.0-only */
#include <assert.h>
#include "touch.h"

int main(void)
{
    struct pointer p = {0};
    assert(hit(80, 0) == IDLE && hit(719, 479) == IDLE);
    assert(hit(800, 0) == IDLE && hit(0, 480) == IDLE && hit(-1, 0) == IDLE);
    assert(hit(79, 79) == FORWARD && hit(720, 0) == LEAVE && hit(799, 479) == RUN);
    for (int a = FORWARD; a <= RUN; ++a) {
        unsigned x = a >= LEAVE ? 760 : 40;
        unsigned y = ((a - 1) % 6) * 80 + 40;
        assert(hit(x, y) == a);
        press(&p, hit(x, y));
        assert(release(&p, hit(x, y)) == a);
        assert(sample(&p) == IDLE && release(&p, a) == IDLE);
        press(&p, a);
        int once = a == LEAVE || a == RESTART || a == WEAPON;
        assert(sample(&p) == (once ? IDLE : a));
        assert(sample(&p) == (once ? IDLE : a));
        assert(release(&p, a) == (once ? a : IDLE));
        assert(sample(&p) == IDLE);
        press(&p, a);
        assert(release(&p, IDLE) == IDLE);
        press(&p, a);
        cancel(&p);
        assert(release(&p, a) == IDLE);
    }
    press(&p, FIRE);
    assert(release(&p, LEAVE) == IDLE);
    return 0;
}
