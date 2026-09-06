import type { Store } from 'pinia'

interface UserStoreState {
    username: string
    permissions: string[]
}

interface UserStoreActions {
    setLoginInfo(data: { username?: string; permissions?: string[] }): void
    hasPermission(code: string): boolean
    logout(): void
}

export declare function useUserStore(): Store<'user', UserStoreState, {}, UserStoreActions>
