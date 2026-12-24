'use client';

// « /skills » : les recettes de l'utilisateur (créer, modifier, supprimer) et les skills de Claude Code. Toucher une
// ligne l'écrit dans le champ du Chat, prête à être complétée.
import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronLeft, Pencil, Plus, RotateCw, Search } from 'lucide-react';
import { toast } from 'sonner';
import { Sheet } from './Sheet';
import { plain } from './commands';
import { errorText, httpMessage } from './http';
import { IconButton, SectionHeader, cx } from './ui';
import type { Recipe, Skill, Skills } from './useSkills';

type Draft = Recipe & { /** Nom d'avant, vide pour une nouvelle. */ was: string };
const EMPTY: Draft = { name: '', description: '', text: '', was: '' };

/** Recettes écrites mais pas enregistrées, par recette modifiée ('' : une nouvelle). Rangées à chaque frappe : fermer la
 *  feuille ou en ouvrir une autre n'en perd aucune. */
const drafts = new Map<string, Draft>();

/** De quoi commencer, tant qu'on n'a aucune recette. */
const IDEAS: Recipe[] = [
  {
    name: 'relis',
    description: 'Corrige un texte sans changer le ton',
    text: 'Corrige les fautes de ce texte et les phrases bancales, sans changer le ton ni ajouter d’idées. Donne le texte corrigé, puis en une ligne ce que tu as changé.',
  },
  {
    name: 'explique',
    description: 'Explique simplement',
    text: 'Explique-moi ceci simplement, comme à quelqu’un qui découvre le sujet : l’idée en une phrase, un exemple concret, puis ce qu’il faut retenir.',
  },
  {
    name: 'mail',
    description: 'Écrit un mail court',
    text: 'Écris un mail court et naturel à partir de ces indications : $ARGUMENTS. Donne l’objet, puis le texte.',
  },
];

async function put(body: Draft): Promise<string> {
  const r = await fetch('/backend/api/recipes', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const data = (await r.json().catch(() => null)) as { name?: string; detail?: unknown } | null;
  if (r.ok && data?.name) return data.name;
  throw new Error(typeof data?.detail === 'string' ? data.detail : httpMessage(r.status, true));
}

const matches = (k: Skill, q: string) =>
  !q || plain(k.name).includes(q) || plain(k.description).includes(q);

const field =
  'text-label placeholder:text-label-3 text-body lg:text-subhead w-full bg-transparent px-4 py-3 outline-none';

export function SkillsSheet({
  skills,
  load,
  claudeOn,
  onUse,
  onClose,
}: {
  skills: Skills | null;
  load: (fresh?: boolean) => Promise<void>;
  /** Faux en mode Privé : rien ne part chez Claude. */
  claudeOn: boolean;
  onUse: (name: string) => void;
  onClose: () => void;
}) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [query, setQuery] = useState('');
  useEffect(() => {
    void load();
  }, [load]);
  const q = plain(query.trim());
  const recipes = useMemo(() => (skills?.recipes ?? []).filter((k) => matches(k, q)), [skills, q]);
  const claude = useMemo(() => (skills?.claude ?? []).filter((k) => matches(k, q)), [skills, q]);

  const create = () => setDraft(drafts.get('') ?? EMPTY);
  return (
    <>
      <Sheet
        label="Skills"
        title="Skills"
        leading={<IconButton icon={Plus} label="Nouvelle recette" onClick={create} />}
        onClose={onClose}
      >
        {(close) => {
          const use = (name: string) => close(() => onUse(name));
          return (
            <div className="space-y-5">
              <label className="bg-fill-3 flex h-11 items-center gap-2 rounded-full px-4 lg:h-9">
                <Search className="text-label-3 h-4 w-4 shrink-0" aria-hidden />
                <input
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Rechercher"
                  aria-label="Rechercher une skill"
                  className="text-label placeholder:text-label-3 text-body lg:text-subhead min-w-0 flex-1 bg-transparent outline-none"
                />
              </label>

              {drafts.size > 0 && (
                <ul className="cell rounded-card divide-inset overflow-hidden">
                  {[...drafts.values()].map((d) => (
                    <li key={d.was}>
                      <button
                        type="button"
                        onClick={() => setDraft(d)}
                        className="flex min-h-12 w-full items-center gap-3 px-4 py-2 text-left"
                      >
                        <Pencil className="text-label-2 h-4 w-4 shrink-0" aria-hidden />
                        <span className="min-w-0 flex-1">
                          <span className="text-label text-body lg:text-subhead block truncate font-medium">
                            {d.name ? `/${d.name}` : 'Nouvelle recette'}
                          </span>
                          <span className="text-label-2 text-footnote block">
                            Pas encore enregistrée
                          </span>
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}

              <section aria-label="Tes recettes">
                <SectionHeader>Tes recettes</SectionHeader>
                {recipes.length > 0 ? (
                  <ul className="cell rounded-card divide-inset overflow-hidden">
                    {recipes.map((r) => (
                      <li key={r.name} className="flex items-center pr-1.5">
                        <Use skill={r} onUse={use} />
                        <IconButton
                          bare
                          icon={Pencil}
                          label={`Modifier /${r.name}`}
                          onClick={() => setDraft(drafts.get(r.name) ?? { ...r, was: r.name })}
                        />
                      </li>
                    ))}
                  </ul>
                ) : skills?.recipes.length ? (
                  <p className="text-label-2 text-footnote px-4">Aucune recette ne correspond.</p>
                ) : (
                  <>
                    <p className="text-label-2 text-footnote mb-2.5 px-4">
                      Une consigne que tu écris une fois et que tu relances par son nom, avec
                      n’importe quelle IA. Pour commencer :
                    </p>
                    <ul className="cell rounded-card divide-inset overflow-hidden">
                      {IDEAS.map((r) => (
                        <li key={r.name}>
                          <Use
                            skill={r}
                            onUse={() => setDraft(drafts.get('') ?? { ...r, was: '' })}
                          />
                        </li>
                      ))}
                    </ul>
                  </>
                )}
              </section>

              {claudeOn && (
                <section aria-label="Skills de Claude">
                  <SectionHeader
                    aside={
                      <IconButton
                        bare
                        icon={RotateCw}
                        label="Relire la liste de Claude"
                        onClick={() => void load(true)}
                      />
                    }
                  >
                    Skills de Claude
                  </SectionHeader>
                  {claude.length > 0 && (
                    <p className="text-label-2 text-footnote mb-2.5 px-4">
                      Elles passent par internet : la demande part à Claude, quel que soit le
                      cerveau choisi. Un texte privé reste ici.
                    </p>
                  )}
                  {claude.length > 0 ? (
                    <ul className="cell rounded-card divide-inset overflow-hidden">
                      {claude.map((k) => (
                        <li key={k.name}>
                          <Use skill={k} onUse={use} />
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p role="status" className="text-label-2 text-footnote px-4">
                      {!skills || skills.loading
                        ? 'Claude donne sa liste…'
                        : skills.claude.length
                          ? 'Aucune skill ne correspond.'
                          : 'Aucune pour l’instant : Claude Code n’est pas installé ou ne répond pas.'}
                    </p>
                  )}
                </section>
              )}
            </div>
          );
        }}
      </Sheet>
      {/* Par-dessus la liste : Retour (téléphone, navigateur) et Échap y ramènent. */}
      {draft && (
        <Editor
          key={draft.was}
          initial={draft}
          saved={skills?.recipes.find((r) => r.name === draft.was)}
          onBack={() => setDraft(null)}
        />
      )}
    </>
  );
}

function Use({ skill, onUse }: { skill: Skill; onUse: (name: string) => void }) {
  return (
    <button
      type="button"
      onClick={() => onUse(skill.name)}
      className="flex min-h-12 w-full min-w-0 flex-1 flex-col justify-center px-4 py-2 text-left transition-colors hover:bg-white/[0.04] lg:min-h-11"
    >
      <span className="text-label text-body lg:text-subhead font-medium [overflow-wrap:anywhere]">
        /{skill.name}
      </span>
      {skill.description && (
        <span className="text-label-2 text-footnote line-clamp-2">{skill.description}</span>
      )}
    </button>
  );
}

function Editor({
  initial,
  saved,
  onBack,
}: {
  initial: Draft;
  /** Recette telle qu'elle est enregistrée, quand on en modifie une. */
  saved?: Recipe;
  onBack: () => void;
}) {
  const [draft, setDraft] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const name = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    if (!initial.name && !window.matchMedia('(pointer: coarse)').matches) name.current?.focus();
  }, [initial.name]);
  const set = (part: Partial<Draft>) => {
    setError('');
    const next = { ...draft, ...part };
    setDraft(next);
    const same =
      saved &&
      next.name === saved.name &&
      next.description === saved.description &&
      next.text === saved.text;
    if (same || !(next.name.trim() || next.text.trim())) drafts.delete(initial.was);
    else drafts.set(initial.was, next);
  };
  const save = async () => {
    setBusy(true);
    try {
      const name = await put(draft);
      drafts.delete(initial.was);
      window.dispatchEvent(new Event('nova:skills'));
      toast.success(`Recette /${name} enregistrée`);
      onBack();
    } catch (e) {
      setError(errorText(e, true));
      setBusy(false);
    }
  };
  const remove = async () => {
    setBusy(true);
    try {
      const r = await fetch(`/backend/api/recipes/${encodeURIComponent(draft.was)}`, {
        method: 'DELETE',
      });
      if (!r.ok && r.status !== 404) throw new Error(httpMessage(r.status, true));
      const gone = r.ok ? ((await r.json()) as Recipe) : null;
      drafts.delete(initial.was);
      window.dispatchEvent(new Event('nova:skills'));
      // Rend la recette enregistrée, pas ce qui était en train de s'écrire.
      toast(`Recette /${draft.was} supprimée`, {
        action: gone
          ? {
              label: 'Annuler',
              onClick: () =>
                void put({
                  name: gone.name,
                  description: gone.description,
                  text: gone.text,
                  was: '',
                })
                  .then(() => window.dispatchEvent(new Event('nova:skills')))
                  .catch((e: Error) => toast.error(e.message)),
            }
          : undefined,
      });
      onBack();
    } catch (e) {
      setError(errorText(e, true));
      setBusy(false);
    }
  };
  return (
    <Sheet
      label={initial.was ? `Modifier /${initial.was}` : 'Nouvelle recette'}
      title={initial.was ? `/${initial.was}` : 'Nouvelle recette'}
      leading={<IconButton icon={ChevronLeft} label="Retour aux skills" onClick={onBack} />}
      onClose={onBack}
    >
      {() => (
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <div className="cell rounded-card divide-inset overflow-hidden">
            <div className="flex items-center">
              <span aria-hidden className="text-label-2 text-body lg:text-subhead pl-4">
                /
              </span>
              <input
                ref={name}
                value={draft.name}
                onChange={(e) => set({ name: e.target.value })}
                placeholder="nom"
                aria-label="Nom"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                maxLength={40}
                className={cx(field, 'pl-1')}
              />
            </div>
            <input
              value={draft.description}
              onChange={(e) => set({ description: e.target.value })}
              placeholder="À quoi elle sert (facultatif)"
              aria-label="Description"
              maxLength={200}
              className={field}
            />
            <textarea
              value={draft.text}
              onChange={(e) => set({ text: e.target.value })}
              placeholder="Ce que l’IA doit faire"
              aria-label="Consigne"
              rows={8}
              maxLength={20000}
              className={cx(field, 'block min-h-40 resize-y')}
            />
          </div>
          <p className="text-label-2 text-footnote px-4">
            Ce que tu écris après le nom s’ajoute à la fin, ou à la place de{' '}
            <code className="bg-fill-3 rounded px-1">$ARGUMENTS</code>.
          </p>
          {error && (
            <p role="alert" className="text-sys-red text-footnote px-4">
              {error}
            </p>
          )}
          <button
            type="submit"
            disabled={busy || !draft.name.trim() || !draft.text.trim()}
            className="btn-tint text-headline flex h-[50px] w-full items-center justify-center rounded-full px-5 font-semibold disabled:opacity-50 lg:h-10 lg:text-[15px]"
          >
            Enregistrer
          </button>
          {initial.was && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void remove()}
              className="text-sys-red text-body lg:text-subhead hit-44 relative mx-auto block px-4 py-2 disabled:opacity-50"
            >
              Supprimer
            </button>
          )}
        </form>
      )}
    </Sheet>
  );
}
