import { en } from "./en";
import { zhTW } from "./zh-TW";
import { deepMerge } from "./merge";
import { useUi } from "../stores/ui";
import type { Language } from "./types";

export type { Language };
export type Dict = typeof en;

const DICT_EN: Dict = en;
// Computed once at module load — a full merge, so any key zh-TW.ts omits
// transparently falls back to English at every nesting level.
const DICT_ZH_TW: Dict = deepMerge(en, zhTW);

export function useT(): Dict {
  const language = useUi((s) => s.language);
  return language === "zh-TW" ? DICT_ZH_TW : DICT_EN;
}

/** Non-hook accessor for plain (non-component) modules — e.g. api/client.ts's
 * errorText(), which runs outside React render and can't call useT(). */
export function getT(): Dict {
  return useUi.getState().language === "zh-TW" ? DICT_ZH_TW : DICT_EN;
}
