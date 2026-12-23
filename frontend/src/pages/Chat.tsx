import { FormEvent, useEffect, useRef, useState } from "react";
import { Send, Trash2 } from "lucide-react";
import { api, errorText } from "../api/client";
import { ChatHistoryResponse, ChatResponse } from "../api/types";
import ModuleGuide from "../components/ModuleGuide";
import { Markdown } from "../components/Markdown";
import { ErrorNote, Section } from "../components/ui";
import { useT } from "../i18n";

interface Message { role: "user" | "assistant"; content: string }

export default function Chat() {
  const t = useT();
  const SUGGESTED = t.chatPage.suggested;
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // history is persisted server-side (GET/DELETE /ai/chat/history) so it
    // survives a cleared browser or a different device
    api.get<ChatHistoryResponse>("/ai/chat/history")
      .then((r) => setMessages(r.messages.map(({ role, content }) => ({ role, content }))))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const send = async (text: string) => {
    const content = text.trim();
    if (!content || busy) return;
    const next: Message[] = [...messages, { role: "user", content }];
    setMessages(next);
    setInput("");
    setBusy(true);
    setError(null);
    try {
      const resp = await api.post<ChatResponse>("/ai/chat", {
        messages: next.slice(-20),  // bounded history; live market context injected server-side
      });
      setMessages((m) => [...m, { role: "assistant", content: resp.reply }]);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    send(input);
  };

  const clearHistory = async () => {
    setMessages([]);
    await api.del("/ai/chat/history").catch(() => undefined);
  };

  return (
    <div className="flex h-full flex-col">
      <Section title={t.chatPage.header} className="!h-auto shrink-0 mb-4" right={
        <button className="btn-secondary" onClick={clearHistory}>
          <Trash2 size={14} aria-hidden="true" />{t.chatPage.clearHistory}
        </button>
      }>
        {null}
      </Section>
      <div className="flex min-h-0 flex-1 flex-col rounded border border-zinc-800 bg-zinc-900/30">
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
          {messages.length === 0 && (
            <div className="space-y-2">
              <div className="text-xs text-zinc-500">{t.chatPage.tryOneOfThese}</div>
              {SUGGESTED.map((s) => (
                <button key={s} className="block text-left text-xs text-emerald-400 hover:underline"
                        onClick={() => send(s)}>
                  → {s}
                </button>
              ))}
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`max-w-3xl text-xs leading-relaxed ${
              m.role === "user"
                ? "ml-auto rounded bg-emerald-900/40 px-3 py-2 text-emerald-100"
                : "rounded bg-zinc-800/60 px-3 py-2 text-zinc-200"
            }`}>
              {m.role === "user"
                ? <pre className="whitespace-pre-wrap font-sans">{m.content}</pre>
                : <Markdown>{m.content}</Markdown>}
            </div>
          ))}
          {busy && <div className="text-xs text-zinc-500 animate-pulse">{t.chatPage.analystThinking}</div>}
          {error && <ErrorNote text={error} />}
          <div ref={bottomRef} />
        </div>
        <form onSubmit={submit} className="flex shrink-0 gap-2 border-t border-zinc-800 p-3">
          <input className="input flex-1" placeholder={t.chatPage.inputPlaceholder}
                 value={input} onChange={(e) => setInput(e.target.value)} disabled={busy} />
          <button type="submit" className="btn-primary" disabled={busy || !input.trim()}>
            <Send size={14} aria-hidden="true" />{t.chatPage.send}
          </button>
        </form>
      </div>
      <div className="mt-4 shrink-0">
        <ModuleGuide id="chat" />
      </div>
    </div>
  );
}
