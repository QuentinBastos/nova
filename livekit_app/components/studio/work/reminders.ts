// Heures de rappel proposées en un geste (menu d'un ticket, fiche d'une tâche). Sans dépendance : testé par
// Node depuis tests/test_travail_audit.py.
import { macNow } from './clock';

const pad2 = (n: number) => String(n).padStart(2, '0');
export const localStamp = (d: Date) =>
  `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;

/** Rappels en un geste (menu d'un ticket, fiche d'une tâche), à l'heure du Mac : ce matin 9h la nuit (avant 5 h,
 *  « demain matin » se dit de ce matin), ce soir 18h s'il n'est pas passé, demain 9h, lundi 9h s'il diffère. */
export function reminderPresets(now = macNow()): { label: string; at: string }[] {
  const at = (days: number, hour: number) => {
    const d = new Date(now);
    d.setDate(d.getDate() + days);
    d.setHours(hour, 0, 0, 0);
    return d;
  };
  const out: { label: string; at: string }[] = [];
  const night = now.getHours() < 5;
  if (night) out.push({ label: 'Ce matin 9\u00a0h', at: localStamp(at(0, 9)) });
  if (now < at(0, 18)) out.push({ label: 'Ce soir 18\u00a0h', at: localStamp(at(0, 18)) });
  if (!night) out.push({ label: 'Demain 9\u00a0h', at: localStamp(at(1, 9)) });
  const dow = now.getDay();
  const monday = dow === 1 && now.getHours() < 9 ? at(0, 9) : at((1 - dow + 7) % 7 || 7, 9);
  if (!out.some((o) => o.at === localStamp(monday)))
    out.push({ label: 'Lundi 9\u00a0h', at: localStamp(monday) });
  return out.sort((a, b) => a.at.localeCompare(b.at));
}
