// What the game is told about its focus while the Home button's quit prompt opens and closes on the Mac: the front end itself (../front_mac.m, from front_run on) with the host's
// nn::oe behind it (t_home_focus_oe.c), driven by a pad's button reports and the window's own notifications. The window is made but never shown, the test never becomes the
// active app, no device is opened, and the clock is the test's, so a hold takes no time. The rest of the host is stubs that do nothing (t_home_focus_stub.c).
// DM_PAD_BACKGROUND (Controllers in the background) and DM_FOCUS_KEEP are read from the environment, as in a game
#include "../front_mac.m"
#import <objc/runtime.h>

int game_focus_state(void);       // t_home_focus_oe.c
int game_focus_messages(void);
int g_swkbd_min_chars;            // hle_swkbd.c
static double g_now = 100;        // the front end's clock (hq_poll)
CFTimeInterval CACurrentMediaTime(void) { return g_now; }
uint64_t now_ns(void) { return (uint64_t)(g_now * 1e9); }
static uint64_t g_game_buttons;   // what player 1 holds, as the game reads it
void dm_pad_set_player(int player, uint64_t buttons, int32_t lx, int32_t ly, int32_t rx, int32_t ry) { (void)lx; (void)ly; (void)rx; (void)ry; if (!player) g_game_buttons = buttons; }

static int checks, fails;
static const char *const state_name[] = {"?", "1 (in focus)", "2 (out of focus)", "3 (background)"};
static void game_is(int want, const char *when) {
    int got = game_focus_state(); checks++; fails += got != want;
    printf("%s %s: the game's focus state is %s%s%s\n", got == want ? "✓" : "✗", when, state_name[got & 3], got == want ? "" : ", expected ", got == want ? "" : state_name[want]);
}
#define CHECK(c, msg) do { checks++; int ok_ = !!(c); fails += !ok_; printf("%s %s\n", ok_ ? "✓" : "✗", msg); } while (0)

// The window's state as AppKit would have it: the test sends the notification the front end listens for, after the state changed as AppKit does
static BOOL g_key, g_mini;
static void window_sends(NSNotificationName n) { [NSNotificationCenter.defaultCenter postNotificationName:n object:g_win]; }
static void other_app_clicked(void) { g_key = NO; window_sends(NSWindowDidResignKeyNotification); }
static void game_window_clicked(void) { g_key = YES; window_sends(NSWindowDidBecomeKeyNotification); }
static void minimized(void) { g_mini = YES; if (g_key) other_app_clicked(); window_sends(NSWindowDidMiniaturizeNotification); }
static void restored(void) { g_mini = NO; window_sends(NSWindowDidDeminiaturizeNotification); game_window_clicked(); }

static gip_pad g_pad = {.name = "test pad"};   // a pad the host reads itself (pad_gip_mac.h), whose reports the test writes
static void pad_reports(int home, uint64_t buttons) { g_pad.st.guide = home; g_pad.st.buttons = buttons; gippad_read(&g_pad); }
static void home_held(void) {   // for the 2 s that open the prompt, then let go
    pad_reports(1, 0); g_now += HQ_HOLD_S + 0.1; pad_reports(1, 0); pad_reports(0, 0);
    CHECK(g_hq.phase == HQ_PROMPT, "Home held for 2 s: the quit prompt is open");
}
static void scenario(void) {
    int bg = g_in.pad_bg, keep = g_focus_keep;   // keep: the game keeps its focus while another app is in front (with bg, unless DM_FOCUS_KEEP=0)
    g_pad.next = g_gippads; g_gippads = &g_pad; gippad_attach(&g_pad);
    game_window_clicked(); game_is(1, "playing"); game_focus_messages();

    home_held(); game_is(2, "prompt open"); CHECK(game_focus_messages() > 0, "the game was told");
    pad_reports(0, DM_BTN_B); game_is(1, "prompt closed with B"); CHECK(g_game_buttons == 0, "the B that closed it does not reach the game");
    pad_reports(0, 0); CHECK(game_focus_messages() > 0, "the game was told");

    // Another app takes the window's focus, which closes the prompt: the game is as without a prompt (without bg out of focus, its pads released)
    home_held(); pad_reports(0, DM_BTN_UP); CHECK(g_game_buttons == 0, "a button held in the prompt does not reach the game");
    game_focus_messages(); other_app_clicked(); CHECK(g_hq.phase == HQ_IDLE, "another app clicked: the prompt is gone");
    game_is(keep ? 1 : 2, "another app clicked with the prompt open"); CHECK(!keep == !game_focus_messages(), keep ? "the game was told" : "no news for the game");
    CHECK(g_game_buttons == (bg ? DM_BTN_UP : 0), bg ? "the game has the pad again, with the button that is held" : "the pad stays released");
    pad_reports(0, DM_BTN_X); CHECK(g_game_buttons == (bg ? DM_BTN_X : 0), bg ? "and plays on in the background" : "and is not read in the background"); pad_reports(0, 0);
    game_window_clicked(); game_is(1, "back in the game's window");

    home_held(); minimized(); game_is(3, "minimized with the prompt open"); CHECK(g_hq.phase == HQ_IDLE && !g_in.pad_on, "the prompt is gone, the pad released");
    restored(); game_is(1, "restored");

    // The game opens a system dialog (an applet, which has the focus until it closes) under the prompt
    home_held(); dm_applet_enter("test"); input_modal_begin(); other_app_clicked(); game_is(2, "a dialog opened with the prompt open");
    CHECK(g_hq.phase == HQ_IDLE, "the prompt is gone");
    input_modal_end(); dm_applet_leave(); game_is(keep ? 1 : 2, "the dialog closed, another app in front");
    game_window_clicked(); game_is(1, "back in the game's window");

    if (!bg) return;   // the pads are not read while another app is in front, so no prompt opens there
    other_app_clicked(); game_is(keep ? 1 : 2, "playing in the background");
    home_held(); game_is(2, "prompt open in the background");
    game_window_clicked(); CHECK(g_hq.phase == HQ_PROMPT, "the game's window clicked: the prompt is still open"); game_is(2, "the game's window clicked with the prompt open");
    pad_reports(0, DM_BTN_B); pad_reports(0, 0); game_is(1, "prompt closed with B");
    other_app_clicked(); home_held(); pad_reports(0, DM_BTN_B); pad_reports(0, 0); game_is(keep ? 1 : 2, "prompt opened and closed in the background");
}

// No window on the screen, no Dock icon, no activation: the front end's own calls end here
@interface TestApp : NSApplication @end
@implementation TestApp
- (BOOL)setActivationPolicy:(NSApplicationActivationPolicy)p { (void)p; return YES; }
- (void)activateIgnoringOtherApps:(BOOL)f { (void)f; }
- (void)run { scenario(); }
@end
static void window_does(SEL s, id block) {
    Method m = class_getInstanceMethod(NSWindow.class, s);
    if (!m) { printf("✗ NSWindow has no %s\n", sel_getName(s)); exit(1); }
    method_setImplementation(m, imp_implementationWithBlock(block));
}
static void guest(void) { for (;;) pause(); }   // the game's thread

int main(void) {
    @autoreleasepool {
        for (const char *const *e = (const char *const[]){"DM_HID_PADS", "DM_GIP_PADS", "DM_XUSB", "DM_JC1", "DM_MOTION_HID", "DM_PRO_STICKS", NULL}; *e; e++) setenv(*e, "0", 1);   // no device is opened
        setenv("DM_WINDOW", "1", 1);
        [TestApp sharedApplication];
        window_does(@selector(makeKeyAndOrderFront:), ^(NSWindow *w, id s) { (void)w; (void)s; });
        window_does(@selector(isKeyWindow), ^BOOL(NSWindow *w) { return w == g_win && g_key; });
        window_does(@selector(isMiniaturized), ^BOOL(NSWindow *w) { return w == g_win && g_mini; });
        front_run(guest);
    }
    printf("t_home_focus_mac: Controllers in the background %s%s: %d checks, %d failed\n", g_in.pad_bg ? "on" : "off", g_in.pad_bg && !g_focus_keep ? ", DM_FOCUS_KEEP=0" : "", checks, fails);
    return fails != 0;
}
