import {
    createContext,
    useCallback,
    useContext,
    useEffect,
    useRef,
    useState,
    PropsWithChildren,
    useMemo,
} from 'react';

import { useAuth0 } from '@/contexts/Auth0Context';
import { getUserApi, ViewerCreditsFromApi } from '@/api/UserApi';
import { subscribeToAstaCredits } from '@/utils/astaCreditsSubscription';

export interface ViewerCreditsState {
    credits: ViewerCreditsFromApi | null;
    // True only once the API has returned credits; false while loading or when
    // credit tracking is disabled, so credit UI never flashes in and out
    creditsEnabled: boolean;
    lastError: string | null;
    isPolling: boolean;
    // True while balance changes are pushed to the page (Asta credits only)
    isLive: boolean;
    isLoading: boolean;
    isLoadingInitial: boolean;
    updateViewerCredits: () => Promise<void>;
    startPolling: () => void;
    stopPolling: () => void;
}

export const REFRESH_INTERVAL_MS = 60000; // 60 seconds
// While changes are pushed, poll only to catch what is not pushed (an expired hold).
export const LIVE_REFRESH_INTERVAL_MS = 5 * 60000;
// Reconnect a live subscription this often so its access token stays current.
const LIVE_RECONNECT_MS = 30 * 60000;
const LIVE_RETRY_MIN_MS = 30000;
const LIVE_RETRY_MAX_MS = 15 * 60000;

export const DEFAULT_STATE: ViewerCreditsState = {
    credits: null,
    creditsEnabled: false,
    lastError: null,
    isPolling: false,
    isLive: false,
    isLoading: false,
    isLoadingInitial: true,
    updateViewerCredits: async () => {},
    startPolling: () => {},
    stopPolling: () => {},
};

const ViewerCreditsContext = createContext<ViewerCreditsState>(DEFAULT_STATE);

export const useViewerCredits = (): ViewerCreditsState => {
    const context = useContext(ViewerCreditsContext);
    if (!context) {
        throw new Error('useViewerCredits must be used within a ViewerCreditsProvider');
    }
    return context;
};

export type ViewerCreditsProviderProps = PropsWithChildren<{}>;

export const ViewerCreditsProvider = ({ children }: ViewerCreditsProviderProps) => {
    const userApi = getUserApi();

    const [credits, setCredits] = useState<ViewerCreditsFromApi | null>(null);
    const [lastError, setLastError] = useState<string | null>(null);
    const [isPolling, setIsPolling] = useState(false);
    const [isLive, setIsLive] = useState(false);
    const [isLoading, setIsLoading] = useState(false);
    const [isLoadingInitial, setIsLoadingInitial] = useState(true);
    const hasLoadedOnce = useRef(false);

    const { isAuthenticated, getAccessToken } = useAuth0();

    const startPolling = useCallback(() => setIsPolling(true), []);
    const stopPolling = useCallback(() => setIsPolling(false), []);

    const updateViewerCredits = useCallback(async () => {
        if (!isAuthenticated) {
            return;
        }
        setIsLoading(true);
        try {
            const { data } = await userApi.getViewerCredits();
            setCredits(data.credits);
            if (lastError) {
                setLastError(null);
            } else if (!hasLoadedOnce.current) {
                hasLoadedOnce.current = true;
                setIsLoadingInitial(false);
            }
        } catch (error: any) {
            setLastError(error.message);
        } finally {
            setIsLoading(false);
        }
    }, [isAuthenticated, lastError]);

    useEffect(() => {
        if (isAuthenticated) {
            setIsPolling(true);
        } else {
            setIsPolling(false);
            setIsLoadingInitial(true);
            hasLoadedOnce.current = false;
        }
    }, [isAuthenticated]);

    useEffect(() => {
        if (!isAuthenticated || !isPolling) {
            return;
        }
        updateViewerCredits();
        const interval = setInterval(
            updateViewerCredits,
            isLive ? LIVE_REFRESH_INTERVAL_MS : REFRESH_INTERVAL_MS
        );
        return () => clearInterval(interval);
    }, [isAuthenticated, isPolling, isLive, updateViewerCredits]);

    // Asta pushes balance changes; subscribe once /me/credits has named the user.
    // Any failure (no Asta id yet, a refused or dropped socket) leaves the poll above
    // in charge, and the subscription is retried with backoff.
    const refreshRef = useRef(updateViewerCredits);
    refreshRef.current = updateViewerCredits;
    const liveUrl = credits?.backend === 'asta' ? credits.live_updates_url : null;
    const accountId = credits?.account_id ?? null;
    useEffect(() => {
        if (!isAuthenticated || !isPolling || !liveUrl || !accountId) {
            return;
        }
        let stopped = false;
        let failures = 0;
        let timer: ReturnType<typeof setTimeout> | undefined;
        let unsubscribe = () => {};

        const schedule = (ms: number) => {
            clearTimeout(timer);
            timer = setTimeout(connect, ms);
        };
        const reconnect = () => {
            unsubscribe();
            connect();
        };
        async function connect() {
            const token = await getAccessToken().catch(() => '');
            if (stopped) {
                return;
            }
            if (!token) {
                schedule(LIVE_RETRY_MAX_MS);
                return;
            }
            unsubscribe = subscribeToAstaCredits({
                url: liveUrl!,
                userId: accountId!,
                token,
                onOpen: () => {
                    failures = 0;
                    setIsLive(true);
                    clearTimeout(timer);
                    timer = setTimeout(reconnect, LIVE_RECONNECT_MS);
                },
                onBalance: (balance) => {
                    if (!balance) {
                        // The server could not look the balance up; fetch it ourselves.
                        refreshRef.current();
                        return;
                    }
                    setCredits((prev) => (prev ? { ...prev, ...balance } : prev));
                },
                onClose: (wasOpen) => {
                    setIsLive(false);
                    failures = wasOpen ? 1 : failures + 1;
                    schedule(Math.min(LIVE_RETRY_MIN_MS * 2 ** (failures - 1), LIVE_RETRY_MAX_MS));
                },
            });
        }

        connect();
        return () => {
            stopped = true;
            clearTimeout(timer);
            unsubscribe();
            setIsLive(false);
        };
    }, [isAuthenticated, isPolling, liveUrl, accountId, getAccessToken]);

    const creditsEnabled = credits !== null;

    const memoizedState = useMemo<ViewerCreditsState>(
        () => ({
            credits,
            creditsEnabled,
            lastError,
            isPolling,
            isLive,
            isLoading,
            isLoadingInitial,
            updateViewerCredits,
            startPolling,
            stopPolling,
        }),
        [
            credits,
            creditsEnabled,
            lastError,
            isPolling,
            isLive,
            isLoading,
            isLoadingInitial,
            updateViewerCredits,
            startPolling,
            stopPolling,
        ]
    );

    return (
        <ViewerCreditsContext.Provider value={memoizedState}>
            {children}
        </ViewerCreditsContext.Provider>
    );
};
