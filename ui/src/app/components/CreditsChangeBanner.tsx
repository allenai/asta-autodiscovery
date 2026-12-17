import { useEffect, useState } from 'react';
import { Alert, Link, styled } from '@mui/material';

import { useAuth0 } from '@/contexts/Auth0Context';
import { useViewerCredits } from '@/contexts/ViewerCreditsContext';

export const ASTA_CREDITS_FAQ_URL = 'https://asta.allen.ai/faq#asta-credits';

// One key per notice, so dismissing the notice that credits are changing does not
// hide the notice that they have changed, nor a later one that names the date.
const dismissedKey = (backend: string, startDate: string | null) =>
    `creditsChangeBannerDismissed:${backend}${startDate ? `:${startDate}` : ''}`;

/**
 * "2027-01-12" as "January 12, 2027", or null if it isn't a date or has passed (the
 * switch is late, so say "soon" again). Read in UTC so it can't shift a day locally.
 */
function formatStartDate(isoDate: string | null | undefined): string | null {
    if (!isoDate) {
        return null;
    }
    const day = new Date(`${isoDate}T00:00:00Z`);
    if (Number.isNaN(day.getTime())) {
        return null;
    }
    const now = new Date();
    if (day.getTime() < Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) {
        return null;
    }
    return day.toLocaleDateString('en-US', {
        month: 'long',
        day: 'numeric',
        year: 'numeric',
        timeZone: 'UTC',
    });
}

function bannerMessage(backend: string, startDate: string | null): string | undefined {
    if (backend === 'asta') {
        return 'AutoDiscovery sessions now use your Asta credits.';
    }
    if (backend === 'legacy') {
        return startDate
            ? `Credits are changing: starting ${startDate}, AutoDiscovery sessions will use your Asta credits.`
            : 'Credits are changing: AutoDiscovery sessions will soon use your Asta credits.';
    }
    return undefined;
}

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
    // Only the notice that credits are changing names the day they change.
    const isoStart = backend === 'legacy' ? credits?.asta_credits_start_date ?? null : null;
    const startDate = formatStartDate(isoStart);
    const message = backend ? bannerMessage(backend, startDate) : undefined;
    const key = backend ? dismissedKey(backend, startDate ? isoStart : null) : undefined;

    // Hidden until localStorage is read, so a dismissed banner never flashes in.
    const [dismissed, setDismissed] = useState(true);
    useEffect(() => {
        if (key) {
            setDismissed(localStorage.getItem(key) === 'true');
        }
    }, [key]);

    if (!isAuthenticated || !key || !message || dismissed) {
        return null;
    }

    const dismiss = () => {
        localStorage.setItem(key, 'true');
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
