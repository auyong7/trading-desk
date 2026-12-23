/** Bulleted "term — definition" list used inside the per-module guide bodies
 * in guides.tsx. Split into its own file so guides.tsx (a data file of
 * guide content) doesn't mix a component export with its data exports. */
export function Concepts({ items }: { items: Array<[string, string]> }) {
  return (
    <ul className="ml-4 list-disc space-y-0.5">
      {items.map(([term, text]) => (
        <li key={term}>
          <span className="font-medium text-zinc-300">{term}</span> — {text}
        </li>
      ))}
    </ul>
  );
}
