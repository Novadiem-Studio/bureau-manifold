import { connection } from "next/server";
import { Console } from "../components/Console";

// The only server code in web/. The voice agent id is read per request, so it comes from the
// environment `next start` runs in, never from build time. It is not a secret: the widget needs
// it in the browser anyway. Empty or blank means voice is off.
export default async function Page() {
  await connection();
  const agentId = process.env.BUREAU_ELEVENLABS_AGENT_ID?.trim() ?? "";
  return <Console voiceAgentId={agentId === "" ? null : agentId} />;
}
