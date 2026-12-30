export interface AuthSessionSnapshot {
  token: string | null
  version: number
}

/** Keeps the live credential in memory and invalidates work from older sessions. */
export function createAuthSession(initialToken: string | null = null) {
  let snapshot: AuthSessionSnapshot = { token: initialToken, version: 0 }

  const replace = (token: string | null): AuthSessionSnapshot => {
    snapshot = { token, version: snapshot.version + 1 }
    return { ...snapshot }
  }

  return {
    current: (): AuthSessionSnapshot => ({ ...snapshot }),
    login(token: string): AuthSessionSnapshot {
      return replace(token.trim() || null)
    },
    logout(): AuthSessionSnapshot {
      return replace(null)
    },
    isCurrent(version: number): boolean {
      return snapshot.version === version
    },
  }
}
