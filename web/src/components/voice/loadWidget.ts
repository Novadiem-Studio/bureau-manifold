import { ELEVENLABS_WIDGET_SRC } from "../../lib/config";

// The custom element the script defines.
const WIDGET_TAG = "elevenlabs-convai";

// The load in progress or done; cleared on failure so a later call tries again.
let loading: Promise<void> | null = null;

/**
 * Adds the ElevenLabs widget script to the page, once. Called only after the operator clicked the
 * voice trigger and the interview run exists: nothing else in web/ loads it. Resolves when the
 * script has loaded; rejects if it fails, removing the failed tag so a retry appends a fresh one.
 */
export function loadWidget(): Promise<void> {
  if (loading !== null) {
    return loading;
  }
  // Already loaded by an earlier copy of this module (a hot reload): the element is defined.
  if (customElements.get(WIDGET_TAG) !== undefined) {
    return Promise.resolve();
  }
  const script = document.createElement("script");
  script.async = true;
  script.src = ELEVENLABS_WIDGET_SRC;
  const attempt = new Promise<void>((resolve, reject) => {
    script.addEventListener("load", () => resolve(), { once: true });
    script.addEventListener(
      "error",
      () => {
        script.remove();
        loading = null;
        reject(new Error("The voice widget did not load."));
      },
      { once: true },
    );
  });
  loading = attempt;
  document.head.appendChild(script);
  return attempt;
}
