import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

export function Markdown({ children, className = "" }: { children: string; className?: string }) {
  return (
    <div className={`text-xs leading-relaxed text-zinc-300 ${className}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        // AI output is untrusted: an injected ![](https://evil/?d=...) would
        // fetch on render and leak data, so images never render (LLM audit
        // 2026-12-03, LLM05); links open in a new tab without a referrer.
        disallowedElements={["img"]}
        components={{
          a: (p) => <a target="_blank" rel="noopener noreferrer nofollow" {...p} />,
          h1: (p) => <h3 className="mt-3 mb-1 text-sm font-semibold text-zinc-100" {...p} />,
          h2: (p) => <h3 className="mt-3 mb-1 text-sm font-semibold text-zinc-100" {...p} />,
          h3: (p) => <h4 className="mt-2 mb-1 text-xs font-semibold text-zinc-100" {...p} />,
          h4: (p) => <h4 className="mt-2 mb-1 text-xs font-semibold text-zinc-100" {...p} />,
          p: (p) => <p className="my-1.5" {...p} />,
          ul: (p) => <ul className="my-1.5 list-disc space-y-0.5 pl-5" {...p} />,
          ol: (p) => <ol className="my-1.5 list-decimal space-y-0.5 pl-5" {...p} />,
          strong: (p) => <strong className="font-semibold text-zinc-100" {...p} />,
          code: (p) => <code className="rounded bg-zinc-800 px-1 py-0.5" {...p} />,
          hr: () => <hr className="my-2 border-zinc-800" />,
          table: (p) => <div className="my-2 overflow-x-auto"><table className="w-full text-left" {...p} /></div>,
          th: (p) => <th className="border-b border-zinc-700 px-2 py-1 font-semibold text-zinc-100" {...p} />,
          td: (p) => <td className="border-b border-zinc-800 px-2 py-1" {...p} />,
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
