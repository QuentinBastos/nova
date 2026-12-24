'use client';

// Recettes de l'utilisateur et skills de Claude Code (backend/skills.py), lues quand on commence à taper « / » et relues
// quand Nova annonce qu'elles ont changé (ici, ou sur un autre appareil).
import { useCallback, useEffect, useRef, useState } from 'react';

export interface Skill {
  name: string;
  description: string;
}
export interface Recipe extends Skill {
  text: string;
}
export interface Skills {
  recipes: Recipe[];
  claude: Skill[];
  /** Claude Code redonne sa liste en ce moment. */
  loading: boolean;
}

export const NO_SKILLS: Skills = { recipes: [], claude: [], loading: false };

export function useSkills() {
  const [skills, setSkills] = useState<Skills | null>(null);
  const wanted = useRef(false);
  const load = useCallback(async (fresh = false) => {
    wanted.current = true;
    try {
      const r = await fetch(`/backend/api/skills${fresh ? '?fresh=1' : ''}`, { cache: 'no-store' });
      if (r.ok) setSkills((await r.json()) as Skills);
    } catch {
      /* Nova injoignable : la liste déjà lue reste */
    }
  }, []);
  useEffect(() => {
    const onChange = () => {
      if (wanted.current) void load();
    };
    window.addEventListener('nova:skills', onChange);
    return () => window.removeEventListener('nova:skills', onChange);
  }, [load]);
  return { skills, load };
}
