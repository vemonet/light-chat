import { createMemo, createSignal, For, onMount, Show } from "solid-js";
import type { ChatController } from "../store.ts";
import type { Feedback, FilePart, Message } from "../types.ts";
import { CheckIcon, CopyIcon, ThumbDownIcon, ThumbUpIcon } from "./icons.tsx";
import { Tooltip } from "./Tooltip.tsx";
import { Blocks, copy, Elapsed, FileChip, formatDuration, toBlocks } from "./Parts.tsx";

const pad = (n: number) => String(n).padStart(2, "0");
const day = (d: Date) => `${d.getFullYear()}.${pad(d.getMonth() + 1)}.${pad(d.getDate())}`;
const time = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;

/** 24h time for today's messages, `2026.12.28 · 23:12` otherwise */
const formatDate = (d: Date) => (d.toDateString() === new Date().toDateString() ? time(d) : `${day(d)} · ${time(d)}`);

/** Full date shown on hover, with the generation time when known: `2026.12.28 · 23:12:30 in 1m12s` */
const formatFull = (d: Date, endedAt?: number) =>
  `${day(d)} · ${time(d)}:${pad(d.getSeconds())}` + (endedAt ? ` in ${formatDuration(endedAt - d.getTime())}` : "");

/** Modal dialog to add a comment to a rating, closed once sent, or by Cancel, Escape or a click outside */
function FeedbackDialog(props: {
  rating: Feedback["rating"];
  send: (comment: string) => Promise<void>;
  onClose: () => void;
}) {
  let dialog!: HTMLDialogElement;
  let form!: HTMLFormElement;
  const [comment, setComment] = createSignal("");
  const [sending, setSending] = createSignal(false);
  const [error, setError] = createSignal<string>();
  // Top layer: above full screen widgets, focus moved to the comment and kept inside
  onMount(() => dialog.showModal());

  const submit = async (e: SubmitEvent) => {
    e.preventDefault();
    setSending(true);
    setError();
    try {
      await props.send(comment().trim());
      dialog.close();
    } catch (err) {
      // Kept open with the comment, to try again
      setError(err instanceof Error ? err.message : String(err));
      setSending(false);
    }
  };

  return (
    <dialog
      ref={dialog}
      class="lc-feedback"
      aria-label="Feedback"
      onClose={() => props.onClose()}
      // The backdrop is the dialog itself, its content is in the form
      onPointerDown={(e) => e.target === dialog && dialog.close()}
    >
      <form ref={form} onSubmit={(e) => void submit(e)}>
        <label class="lc-field">
          <span class="lc-field-label">{props.rating === "up" ? "What did you like?" : "What went wrong?"}</span>
          <textarea
            rows="4"
            placeholder="Optional comment"
            value={comment()}
            onInput={(e) => setComment(e.currentTarget.value)}
            onKeyDown={(e) => e.key === "Enter" && (e.metaKey || e.ctrlKey) && form.requestSubmit()}
          />
        </label>
        <Show when={error()}>
          <div class="lc-error">{error()}</div>
        </Show>
        <div class="lc-feedback-buttons">
          <button type="button" class="lc-btn" onClick={() => dialog.close()}>
            Cancel
          </button>
          <Tooltip label="Send feedback" shortcut="Mod+Enter">
            <button type="submit" class="lc-btn lc-btn-primary" disabled={sending()}>
              Send
            </button>
          </Tooltip>
        </div>
      </form>
    </dialog>
  );
}

export function MessageView(props: { message: Message; streaming: boolean; chat: ChatController }) {
  const m = () => props.message;
  const text = () =>
    m()
      .parts.map((p) => (p.type === "text" ? p.text : ""))
      .join("\n\n")
      .trim();
  const files = () => m().parts.filter((p): p is FilePart => p.type === "file");
  const blocks = createMemo(() => toBlocks(m().parts));
  // Rating picked while its feedback dialog is open
  const [feedback, setFeedback] = createSignal<Feedback["rating"]>();
  // With `onFeedback` the rating is set once sent with its comment, otherwise right away
  const rate = (rating: Feedback["rating"]) =>
    props.chat.options.onFeedback ? setFeedback(rating) : props.chat.rate(m().id, rating);

  return (
    <div class={`lc-msg lc-${m().role}`} data-id={m().id}>
      <Show
        when={m().role === "assistant"}
        fallback={
          <>
            <Show when={files().length}>
              <div class="lc-attachments">
                <For each={files()}>{(file) => <FileChip file={file} />}</For>
              </div>
            </Show>
            <Show when={text()}>
              <div class="lc-bubble">{text()}</div>
            </Show>
          </>
        }
      >
        <div class="lc-content">
          <Blocks blocks={blocks()} active={props.streaming} />
          <Show when={props.streaming && !blocks().length}>
            <div class="lc-dots" aria-label="Loading">
              <span />
              <span />
              <span />
            </div>
          </Show>
          <Show when={m().error}>
            <div class="lc-error">{m().error}</div>
          </Show>
        </div>
      </Show>

      {/* Time elapsed while the response streams, hidden while a steps line shows its own timer */}
      <Show when={props.streaming && blocks()[blocks().length - 1]?.kind !== "steps"}>
        <Elapsed class="lc-msg-elapsed" start={m().createdAt.getTime()} />
      </Show>

      {/* Actions revealed on hover: copy, datetime, rating */}
      <Show when={!props.streaming}>
        <div class="lc-actions">
          <Tooltip label="Copy">
            <button
              type="button"
              class="lc-action lc-copy"
              aria-label="Copy message"
              onClick={(e) => copy(text(), e.currentTarget)}
            >
              <CopyIcon />
              <CheckIcon />
            </button>
          </Tooltip>
          <Show when={m().role === "assistant" && (props.chat.options.onRate || props.chat.options.onFeedback)}>
            <Tooltip label="Good response">
              <button
                type="button"
                class="lc-action"
                classList={{ "lc-selected": m().rating === "up" }}
                aria-label="Good response"
                aria-pressed={m().rating === "up"}
                onClick={() => rate("up")}
              >
                <ThumbUpIcon />
              </button>
            </Tooltip>
            <Tooltip label="Bad response">
              <button
                type="button"
                class="lc-action"
                classList={{ "lc-selected": m().rating === "down" }}
                aria-label="Bad response"
                aria-pressed={m().rating === "down"}
                onClick={() => rate("down")}
              >
                <ThumbDownIcon />
              </button>
            </Tooltip>
          </Show>
          <Tooltip label={formatFull(m().createdAt, m().endedAt)}>
            <time class="lc-time" dateTime={m().createdAt.toISOString()}>
              {formatDate(m().createdAt)}
            </time>
          </Tooltip>
        </div>
      </Show>
      <Show when={feedback()}>
        {(rating) => (
          <FeedbackDialog
            rating={rating()}
            send={(comment) => props.chat.sendFeedback(m().id, rating(), comment)}
            onClose={() => setFeedback()}
          />
        )}
      </Show>
    </div>
  );
}
