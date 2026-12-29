import { PHASE_DEVELOPMENT_SERVER } from "next/constants";
import type { NextConfig } from "next";

const DEFAULT_API_ORIGIN = "http://127.0.0.1:8000";

// Only `next dev` forwards /v1 to the API. Under `next start` a reverse proxy in front owns /v1.
export default function nextConfig(phase: string): NextConfig {
  const base: NextConfig = {
    poweredByHeader: false,
    reactStrictMode: true,
    // Otherwise `next dev` writes an AGENTS.md here whenever it detects a coding agent, which
    // leaves the tree dirty for some runners and not others.
    agentRules: false,
  };
  if (phase !== PHASE_DEVELOPMENT_SERVER) {
    return base;
  }
  const origin = process.env.BUREAU_API_ORIGIN || DEFAULT_API_ORIGIN;
  return {
    ...base,
    async rewrites() {
      return [{ source: "/v1/:path*", destination: `${origin}/v1/:path*` }];
    },
  };
}
