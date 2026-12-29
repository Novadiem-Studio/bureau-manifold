// The operator's bearer lives in memory only: a reload forgets it, and nothing is persisted.

export type TokenListener = (token: string | null) => void;

export interface TokenStore {
  get(): string | null;
  set(token: string): void;
  clear(): void;
  subscribe(listener: TokenListener): () => void;
}

export function createTokenStore(): TokenStore {
  let current: string | null = null;
  const listeners = new Set<TokenListener>();

  const notify = () => {
    for (const listener of [...listeners]) {
      listener(current);
    }
  };

  return {
    get: () => current,
    set(token: string) {
      current = token;
      notify();
    },
    // Notifies even when already empty, so the token dialog opens on the first 401.
    clear() {
      current = null;
      notify();
    },
    subscribe(listener: TokenListener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

export const tokenStore: TokenStore = createTokenStore();
