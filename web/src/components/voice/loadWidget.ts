import {
  ELEVENLABS_WIDGET_DEFINE_TIMEOUT_MS,
  ELEVENLABS_WIDGET_INTEGRITY,
  ELEVENLABS_WIDGET_SRC,
} from "../../lib/config";

export interface WidgetLoaderEnv {
  doc: Document;
  registry: Pick<CustomElementRegistry, "get" | "whenDefined">;
  src: string;
  integrity: string;
  // The custom element the script defines.
  tag: string;
  defineTimeoutMs: number;
}

const LOAD_FAILED = "The voice widget did not load.";
const NOT_DEFINED = "The voice widget did not start.";

/**
 * Builds a loader that adds the widget script to `env.doc.head` once. It resolves only when the
 * script has loaded and defined `env.tag` (allowing `defineTimeoutMs` for that). On a load error
 * or a script that never defines the element, it removes the tag, forgets the attempt and
 * rejects, so the next call starts over with a fresh tag.
 */
export function createWidgetLoader(env: WidgetLoaderEnv): () => Promise<void> {
  const { doc, registry, src, integrity, tag, defineTimeoutMs } = env;
  let loading: Promise<void> | null = null;

  // Resolves once the element is defined; rejects after the timeout.
  const whenDefined = () =>
    new Promise<void>((resolve, reject) => {
      if (registry.get(tag) !== undefined) {
        resolve();
        return;
      }
      const timer = setTimeout(() => reject(new Error(NOT_DEFINED)), defineTimeoutMs);
      registry.whenDefined(tag).then(
        () => {
          clearTimeout(timer);
          resolve();
        },
        () => {
          clearTimeout(timer);
          reject(new Error(NOT_DEFINED));
        },
      );
    });

  return function load(): Promise<void> {
    if (loading !== null) {
      return loading;
    }
    // Already loaded by an earlier copy of this module (a hot reload): the element is defined.
    if (registry.get(tag) !== undefined) {
      return Promise.resolve();
    }
    const existing = Array.from(doc.head.querySelectorAll("script")).find(
      (s) => s.getAttribute("src") === src,
    );
    const script = existing ?? doc.createElement("script");
    const attempt = new Promise<void>((resolve, reject) => {
      const fail = (err: unknown) => {
        script.remove();
        loading = null;
        reject(err instanceof Error ? err : new Error(LOAD_FAILED));
      };
      const onLoaded = () => {
        whenDefined().then(resolve, fail);
      };
      if (existing !== undefined) {
        // A tag added elsewhere may have loaded long ago, so its load event cannot be awaited.
        // shortcut: such a tag still downloading past the timeout is replaced on the retry; it
        // only appears after a hot reload, so tracking its progress is not worth the code.
        onLoaded();
        return;
      }
      script.addEventListener("load", onLoaded, { once: true });
      script.addEventListener("error", () => fail(new Error(LOAD_FAILED)), { once: true });
    });
    loading = attempt;
    if (existing === undefined) {
      script.async = true;
      // Pinned bytes: the browser refuses anything but the exact file the hash names.
      script.setAttribute("integrity", integrity);
      script.setAttribute("crossorigin", "anonymous");
      script.src = src;
      doc.head.appendChild(script);
    }
    return attempt;
  };
}

let defaultLoader: (() => Promise<void>) | null = null;

/**
 * Loads the ElevenLabs widget script. Called only after the operator clicked the voice trigger and
 * the interview run exists: nothing else in web/ loads it. Built on first use, because this module
 * is also evaluated on the server, where there is no document.
 */
export function loadWidget(): Promise<void> {
  defaultLoader ??= createWidgetLoader({
    doc: document,
    registry: customElements,
    src: ELEVENLABS_WIDGET_SRC,
    integrity: ELEVENLABS_WIDGET_INTEGRITY,
    tag: "elevenlabs-convai",
    defineTimeoutMs: ELEVENLABS_WIDGET_DEFINE_TIMEOUT_MS,
  });
  return defaultLoader();
}
