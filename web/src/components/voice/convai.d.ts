// JSX type for the ElevenLabs widget element. Only the attributes this console sets are declared,
// and none of them carries a credential.
import type { DetailedHTMLProps, HTMLAttributes } from "react";

declare module "react" {
  namespace JSX {
    interface IntrinsicElements {
      "elevenlabs-convai": DetailedHTMLProps<HTMLAttributes<HTMLElement>, HTMLElement> & {
        "agent-id": string;
        "dynamic-variables": string;
      };
    }
  }
}
