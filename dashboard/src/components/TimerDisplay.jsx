import React, { useMemo, useState } from 'react';
import { AlarmClock, ChevronDown } from 'lucide-react';
import { toast } from 'react-hot-toast';
import api from '../lib/api';
import { formatCountdown, formatDue, secondsLeft, stepsOf } from '../lib/schedule';
import ScheduledActionCard, { useNow } from './chat/ScheduledActionCard';
import './TimerDisplay.css';

export async function cancelScheduledAction(timerId, onDone) {
    try {
        const response = await api.cancelTimer(timerId);
        if (!response.success) throw new Error('Cancellation failed');
        toast.success('Scheduled action cancelled');
        onDone?.();
    } catch (error) {
        toast.error('Could not cancel that scheduled action');
    }
}

const summary = (timer) => {
    const steps = stepsOf(timer);
    if (!steps.length) return 'Scheduled action';
    return steps.length > 1 ? `${steps[0].label} + ${steps.length - 1} more` : steps[0].label;
};

const TimerDisplay = ({ timers = [], onTimerUpdate }) => {
    const [expanded, setExpanded] = useState(false);
    const now = useNow(timers.length > 0);

    const ordered = useMemo(
        () => [...timers].sort((a, b) => secondsLeft(a, now) - secondsLeft(b, now)),
        [timers, now],
    );

    if (!timers.length) return null;

    const next = ordered[0];
    const left = secondsLeft(next, now);
    const total = Math.max(1, Number(next.duration_seconds) || left || 1);
    const progress = Math.min(100, Math.max(0, 100 - (left / total) * 100));
    const cancel = (id) => cancelScheduledAction(id, onTimerUpdate);

    return (
        <section className={`timer-dock ${expanded ? 'is-open' : ''}`} aria-label="Scheduled actions">
            <button
                type="button"
                className="timer-summary"
                onClick={() => setExpanded((value) => !value)}
                aria-expanded={expanded}
            >
                <span className="timer-summary-glyph"><AlarmClock size={16} aria-hidden="true" /></span>
                <span className="timer-summary-text">
                    <span className="timer-summary-kicker">
                        {timers.length === 1 ? 'Next scheduled' : `${timers.length} scheduled · next`}
                    </span>
                    <span className="timer-summary-label">{summary(next)}</span>
                    <span className="timer-summary-due">At {formatDue(next)}</span>
                </span>
                <time className={`timer-summary-clock ${left <= 60 ? 'is-soon' : ''}`}>{formatCountdown(left)}</time>
                <ChevronDown size={16} className="timer-summary-chevron" aria-hidden="true" />
                <span className="timer-summary-progress" aria-hidden="true"><i style={{ width: `${progress}%` }} /></span>
            </button>
            {expanded && (
                <ul className="timer-list" aria-live="polite">
                    {ordered.map((timer) => (
                        <li key={timer.id}>
                            <ScheduledActionCard timer={timer} onCancel={cancel} variant="dock" />
                        </li>
                    ))}
                </ul>
            )}
        </section>
    );
};

export default TimerDisplay;
