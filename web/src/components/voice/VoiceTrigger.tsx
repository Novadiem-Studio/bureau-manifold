"use client";

interface VoiceTriggerProps {
  // null when BUREAU_ELEVENLABS_AGENT_ID was unset at server start: no trigger at all.
  voiceAgentId: string | null;
  busy: boolean;
  onClick: () => void;
}

/** The opt-in voice button on the interview's first step. Clicking it is the only way in. */
export function VoiceTrigger({ voiceAgentId, busy, onClick }: VoiceTriggerProps) {
  if (voiceAgentId === null) {
    return null;
  }
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={busy}
      aria-busy={busy}
      className="rounded-md border border-accent px-3 py-2 text-sm font-medium text-accent disabled:opacity-50"
    >
      Voice Interview (ElevenLabs)
    </button>
  );
}
