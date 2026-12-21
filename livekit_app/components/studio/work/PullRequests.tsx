'use client';

// PR liées à un ticket (« Fixes #N » ou simple mention) et état de leur CI, dans la fiche.
import {
  CheckCircle2,
  CircleDashed,
  ExternalLink,
  GitMerge,
  GitPullRequest,
  XCircle,
} from 'lucide-react';
import { cx } from '../ui';
import type { PrBadge, PullRequest } from './api';

const STATE: Record<PullRequest['state'], { label: string; tone: string; icon: typeof GitMerge }> =
  {
    OPEN: { label: 'Ouverte', tone: 'text-sys-green', icon: GitPullRequest },
    MERGED: { label: 'Fusionnée', tone: 'text-sys-purple', icon: GitMerge },
    CLOSED: { label: 'Fermée', tone: 'text-sys-red', icon: GitPullRequest },
  };

function Checks({ state }: { state: PullRequest['checks'] }) {
  if (!state) return null;
  if (state === 'SUCCESS')
    return (
      <span className="text-sys-green inline-flex items-center gap-1">
        <CheckCircle2 className="h-3.5 w-3.5" />
        CI verte
      </span>
    );
  if (state === 'FAILURE' || state === 'ERROR')
    return (
      <span className="text-sys-red inline-flex items-center gap-1">
        <XCircle className="h-3.5 w-3.5" />
        CI en échec
      </span>
    );
  return (
    <span className="text-sys-orange inline-flex items-center gap-1">
      <CircleDashed className="h-3.5 w-3.5" />
      CI en cours
    </span>
  );
}

/** Pastille de la carte du tableau : « PR #12 » avec l'état de la PR, et celui de la CI tant qu'elle est ouverte. */
export function PrPill({ pr }: { pr: PrBadge }) {
  const s = STATE[pr.state];
  const Icon = s.icon;
  const ci =
    pr.state !== 'OPEN' || !pr.checks
      ? null
      : pr.checks === 'SUCCESS'
        ? { tone: 'bg-sys-green', label: 'CI verte' }
        : pr.checks === 'FAILURE' || pr.checks === 'ERROR'
          ? { tone: 'bg-sys-red', label: 'CI en échec' }
          : { tone: 'bg-sys-orange', label: 'CI en cours' };
  return (
    <span
      className={cx('flex items-center gap-1', s.tone)}
      title={`${prSpoken(pr)} (vu à l’ouverture de la fiche)`}
    >
      <Icon className="h-3 w-3" aria-hidden />
      <span className="tabular-nums">PR #{pr.number}</span>
      {ci && <span aria-hidden className={cx('h-1.5 w-1.5 rounded-full', ci.tone)} />}
    </span>
  );
}

/** « PR 12 ouverte, CI verte » : pour le nom de la carte lu par les lecteurs d'écran, et la bulle d'aide. */
export function prSpoken(pr: PrBadge): string {
  const state = pr.draft && pr.state === 'OPEN' ? 'brouillon' : STATE[pr.state].label.toLowerCase();
  const ci =
    pr.state !== 'OPEN' || !pr.checks
      ? ''
      : pr.checks === 'SUCCESS'
        ? ', CI verte'
        : pr.checks === 'FAILURE' || pr.checks === 'ERROR'
          ? ', CI en échec'
          : ', CI en cours';
  const more = pr.count > 1 ? ` (et ${pr.count - 1} autre${pr.count > 2 ? 's' : ''})` : '';
  return `PR ${pr.number} ${state}${ci}${more}`;
}

export function PullRequestList({ prs }: { prs: PullRequest[] }) {
  return (
    <ul className="cell rounded-card overflow-hidden">
      {prs.map((pr, i) => {
        const s = STATE[pr.state];
        const Icon = s.icon;
        return (
          <li key={pr.number} className="relative">
            {i > 0 && (
              <span aria-hidden className="bg-separator absolute top-0 right-0 left-12 h-px" />
            )}
            <a
              href={pr.url}
              target="_blank"
              rel="noopener noreferrer"
              className="hover:bg-cell-hover active:bg-cell-2 flex min-h-11 items-center gap-3 px-4 py-2.5 transition-colors"
            >
              <Icon className={cx('h-5 w-5 shrink-0 lg:h-4 lg:w-4', s.tone)} aria-hidden />
              <span className="min-w-0 flex-1">
                <span className="text-body lg:text-subhead text-label line-clamp-2 block">
                  {pr.title}
                </span>
                <span className="text-footnote text-label-2 mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5">
                  <span className="tabular-nums">#{pr.number}</span>
                  <span className={s.tone}>
                    {pr.draft && pr.state === 'OPEN' ? 'Brouillon' : s.label}
                  </span>
                  {pr.closes && pr.state === 'OPEN' && <span>fermera le ticket</span>}
                  {pr.state === 'OPEN' && <Checks state={pr.checks} />}
                </span>
              </span>
              <ExternalLink
                className="text-label-3 h-4 w-4 shrink-0"
                aria-label="Ouvrir sur GitHub"
              />
            </a>
          </li>
        );
      })}
    </ul>
  );
}
