import { Link } from "react-router-dom";
import { GuideId, useGuide } from "../content/guides";
import { useT } from "../i18n";

/** Collapsible "About this module" panel appended to the bottom of each page. */
export default function ModuleGuide({ id }: { id: GuideId }) {
  const guide = useGuide(id);
  const t = useT();
  return (
    <details className="card">
      <summary className="focus-ring -m-1 cursor-pointer select-none rounded p-1 text-[11px] font-semibold uppercase tracking-widest text-zinc-500 transition-colors hover:text-zinc-300">
        {t.moduleGuide.aboutPrefix} {guide.title}
      </summary>
      <div className="mt-2 space-y-2 text-xs leading-relaxed text-zinc-400">
        {guide.body}
        <div>
          <Link to="/glossary" className="focus-ring text-emerald-400 hover:underline">
            {t.moduleGuide.glossaryLink}
          </Link>
        </div>
      </div>
    </details>
  );
}
