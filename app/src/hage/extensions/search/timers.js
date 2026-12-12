// A test replaces `later` to run time by hand.
export const timers = {later: (fn, ms) => setTimeout(fn, ms)};
