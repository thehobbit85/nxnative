// The game's side of t_home_focus_mac.m: the host's own nn::oe (../hle_oe.c) and its two calls a game follows its focus with
#include "../hle_oe.c"
int game_focus_state(void) { return h_oe_GetFocus(); }   // nn::oe::GetCurrentFocusState
int game_focus_messages(void) {   // nn::oe::TryPopNotificationMessage until the queue is empty: how many said that the focus state changed
    int told = 0; for (uint32_t m; h_oe_TryPopMsg(&m);) told += m == MSG_FOCUS;
    return told;
}
