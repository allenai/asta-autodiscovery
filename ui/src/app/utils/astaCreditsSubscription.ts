/**
 * Live Asta credit balances over Asta's GraphQL subscriptions websocket.
 *
 * Speaks the `graphql-transport-ws` protocol directly; one subscription per
 * socket does not need a client library. The server pushes the user's balances
 * after every grant, hold, charge, or release. It does not push when a hold
 * expires, so callers keep a slow poll as well.
 */

const SUBSCRIPTION = `subscription OnUpdateUserCredits($userId: ID!) {
    onUpdateUserCredits(userId: $userId) {
        userCredits {
            types {
                creditType
                balance { grantedCredits consumedCredits pendingCredits availableCredits }
            }
        }
    }
}`;

const SUBSCRIPTION_ID = 'credits';

export interface LiveCreditBalance {
    granted: number;
    consumed: number;
    pending: number;
    available: number;
}

export interface AstaCreditsSubscriptionOptions {
    /** wss:// URL of Asta's GraphQL subscriptions endpoint */
    url: string;
    /** The viewer's Asta user id. The server only accepts the viewer's own. */
    userId: string;
    /** The viewer's Auth0 access token, for an audience Asta accepts */
    token: string;
    creditType?: string;
    /** The server accepted the connection and the subscription is live */
    onOpen: () => void;
    /** New balances; `null` when an update arrived without them */
    onBalance: (balance: LiveCreditBalance | null) => void;
    /**
     * The subscription ended without the caller closing it: the network dropped,
     * or the server refused it (unknown user, token or origin it does not accept).
     */
    onClose: (wasOpen: boolean) => void;
}

/** Subscribe to the viewer's Asta credits. Returns a function that unsubscribes. */
export function subscribeToAstaCredits({
    url,
    userId,
    token,
    creditType = 'general',
    onOpen,
    onBalance,
    onClose,
}: AstaCreditsSubscriptionOptions): () => void {
    let closedByCaller = false;
    let wasOpen = false;
    const ws = new WebSocket(url, 'graphql-transport-ws');
    const send = (message: object) => ws.send(JSON.stringify(message));

    ws.onopen = () =>
        send({ type: 'connection_init', payload: { authorization: `Bearer ${token}` } });

    ws.onmessage = (event: MessageEvent) => {
        let message: any;
        try {
            message = JSON.parse(String(event.data));
        } catch {
            return;
        }
        switch (message?.type) {
            case 'connection_ack':
                send({
                    id: SUBSCRIPTION_ID,
                    type: 'subscribe',
                    payload: { query: SUBSCRIPTION, variables: { userId } },
                });
                wasOpen = true;
                onOpen();
                break;
            case 'ping':
                send({ type: 'pong' });
                break;
            case 'next': {
                const types = message.payload?.data?.onUpdateUserCredits?.userCredits?.types;
                const entry = Array.isArray(types)
                    ? types.find((t: any) => t?.creditType === creditType)
                    : undefined;
                const b = entry?.balance;
                onBalance(
                    b
                        ? {
                              granted: Number(b.grantedCredits) || 0,
                              consumed: Number(b.consumedCredits) || 0,
                              pending: Number(b.pendingCredits) || 0,
                              available: Number(b.availableCredits) || 0,
                          }
                        : null
                );
                break;
            }
            case 'error':
            case 'complete':
                // The server ends a subscription it will not serve without an error.
                ws.close();
                break;
        }
    };

    ws.onclose = () => {
        if (!closedByCaller) {
            onClose(wasOpen);
        }
    };

    return () => {
        closedByCaller = true;
        if (ws.readyState === WebSocket.OPEN) {
            send({ id: SUBSCRIPTION_ID, type: 'complete' });
        }
        ws.close();
    };
}
