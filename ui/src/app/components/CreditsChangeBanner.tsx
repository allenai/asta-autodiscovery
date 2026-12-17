import { useEffect, useState } from 'react';
import { Alert, Link, styled } from '@mui/material';

import { useAuth0 } from '@/contexts/Auth0Context';
import { useViewerCredits } from '@/contexts/ViewerCreditsContext';

export const ASTA_CREDITS_FAQ_URL = 'https://asta.allen.ai/faq#asta-credits';

// One key per credits backend, so dismissing the notice that credits are changing
// does not also hide the notice that they have changed.
const dismissedKey = (backend: string) => `creditsChangeBannerDismissed:${backend}`;

const MESSAGES: Record<string, string> = {
    legacy: 'Credits are changing: starting in January 2027, AutoDiscovery sessions will use your Asta credits.',
    asta: 'AutoDiscovery sessions now use your Asta credits.',
};

/**
 * A dismissible notice, for signed-in users with credits, that credits are moving to Asta.
 *
 * Shown only when the deployment sets CREDITS_BACKEND, as one moving to Asta credits
 * does. Deployments that only turn on their own credits with CREDITS_ENABLED never see it.
 */
export function CreditsChangeBanner() {
    const { isAuthenticated } = useAuth0();
    const { credits } = useViewerCredits();
    const backend = credits?.backend_explicit ? credits.backend : undefined;
    const message = backend ? MESSAGES[backend] : undefined;

    // Hidden until localStorage is read, so a dismissed banner never flashes in.
    const [dismissed, setDismissed] = useState(true);
    useEffect(() => {
        if (backend) {
            setDismissed(localStorage.getItem(dismissedKey(backend)) === 'true');
        }
    }, [backend]);

    if (!isAuthenticated || !backend || !message || dismissed) {
        return null;
    }

    const dismiss = () => {
        localStorage.setItem(dismissedKey(backend), 'true');
        setDismissed(true);
    };

    return (
        <Banner severity="info" onClose={dismiss}>
            {message}{' '}
            <Link href={ASTA_CREDITS_FAQ_URL} target="_blank" rel="noopener noreferrer">
                Learn more about Asta credits
            </Link>
        </Banner>
    );
}

const Banner = styled(Alert)`
    margin: ${({ theme }) => theme.spacing(0, 3, 1)};
`;
