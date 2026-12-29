"use client";

import { useEffect, useState } from "react";
import { LOADER_DELAY_MS } from "../../lib/config";

interface DelayedLoaderProps {
  label?: string;
}

/** Shows nothing for LOADER_DELAY_MS, so fast responses do not flash, then a status loader. */
export function DelayedLoader({ label = "Loading..." }: DelayedLoaderProps) {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setVisible(true), LOADER_DELAY_MS);
    return () => clearTimeout(timer);
  }, []);

  if (!visible) {
    return null;
  }
  return (
    <div role="status" className="loader">
      <span className="loader-dots" aria-hidden="true">
        <span className="loader-dot" />
        <span className="loader-dot" />
        <span className="loader-dot" />
      </span>
      <span className="loader-text">{label}</span>
    </div>
  );
}
