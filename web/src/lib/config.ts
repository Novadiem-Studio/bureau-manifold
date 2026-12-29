// Poll intervals, list limits and timing for the console. One home for every tunable number.

export const TELEMETRY_POLL_MS = 10000;
export const BOARD_POLL_MS = 15000;
export const INBOX_POLL_MS = 30000;
export const WORKSPACE_POLL_MS = 5000;
export const VOICE_POLL_MS = 3000;
export const VOICE_POLL_DEADLINE_MS = 1800000;

export const BOARD_ACTIVE_LIMIT = 50;
export const BOARD_TERMINAL_LIMIT = 10;
export const INBOX_RUN_LIMIT = 25;
export const INBOX_CONCURRENCY = 5;

export const LOADER_DELAY_MS = 300;

export const ELEVENLABS_WIDGET_SRC = "https://unpkg.com/@elevenlabs/convai-widget-embed@0.35.0";
// Subresource integrity for exactly that version: sha384 of dist/index.js in the npm tarball of
// @elevenlabs/convai-widget-embed 0.35.0 (the file the pinned URL serves). Bump both together.
export const ELEVENLABS_WIDGET_INTEGRITY =
  "sha384-DQJX0vl/05nV3wHxwUL07gVha8qWJE5EQCZt3gXW1iAV7+wktICds2Ir+EwAX6Mi";
// How long a loaded widget script gets to define its element before the load counts as failed.
export const ELEVENLABS_WIDGET_DEFINE_TIMEOUT_MS = 5000;
