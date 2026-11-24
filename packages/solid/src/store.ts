import { createContext } from "solid-js";
import { createStore, produce, unwrap } from "solid-js/store";
import { AgUiConnector } from "./connectors/agui.ts";
import { IndexedDBHistory, type ConversationSummary, type HistoryStore } from "./history.ts";
import { uid } from "./utils.ts";
import type {
  ActivityPart,
  ChatEvent,
  ChatOptions,
  ChatSettings,
  Feedback,
  FilePart,
  McpRequest,
  Message,
  ModelOption,
  Part,
  Rating,
  StepPart,
  SubagentPart,
  Theme,
  ToolPart,
} from "./types.ts";

export type ChatController = ReturnType<typeof createChat>;

/** Controller of the chat, for components deep in the tree like widgets */
export const ChatContext = createContext<ChatController>();

const newMessage = (role: Message["role"], parts: Part[]): Message => ({
  id: uid(),
  role,
  parts,
  createdAt: new Date(),
});

/** Sub-agent part with this id, nested sub-agents included */
function findSubagent(parts: Part[], id: string): SubagentPart | undefined {
  for (const p of parts) {
    if (p.type !== "subagent") continue;
    if (p.id === id) return p;
    const nested = findSubagent(p.parts, id);
    if (nested) return nested;
  }
}

/** Activity part with this id, in sub-agents too */
function findActivity(parts: Part[], id: string): ActivityPart | undefined {
  for (const p of parts) {
    if (p.type === "activity" && p.id === id) return p;
    const nested = p.type === "subagent" ? findActivity(p.parts, id) : undefined;
    if (nested) return nested;
  }
}

/** Mark running tools, steps and sub-agents as done and end open timings, e.g. when the stream ends */
function close(parts: Part[], end: number) {
  for (const p of parts) {
    if (p.type === "tool" || p.type === "step") p.status = "done";
    if (p.type === "subagent") {
      if (p.status === "running") p.status = "done";
      close(p.parts, end);
    }
    if ("startedAt" in p && p.startedAt) p.endedAt ??= end;
  }
}

const stringify = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v, null, 2));

/** Apply a normalized stream event to the assistant message being streamed */
function apply(msg: Message, e: ChatEvent) {
  // Events from a sub-agent are added to its parts
  const { parts } = (e.subagent && findSubagent(msg.parts, e.subagent)) || msg;
  const last = parts[parts.length - 1];
  const tool = (id: string) => parts.find((p): p is ToolPart => p.type === "tool" && p.id === id);
  const now = Date.now();
  // A new part ends the thinking step before it
  const push = (p: Part) => {
    if (last?.type === "reasoning") last.endedAt ??= now;
    parts.push(p);
  };
  switch (e.type) {
    case "text":
      if (last?.type === "text") last.text += e.delta;
      else push({ type: "text", text: e.delta });
      break;
    case "reasoning":
      if (last?.type === "reasoning") last.text += e.delta;
      else push({ type: "reasoning", text: e.delta, startedAt: now });
      break;
    case "tool-start":
      push({ type: "tool", id: e.id, name: e.name, server: e.server, args: "", status: "running", startedAt: now });
      break;
    case "tool-args": {
      const t = tool(e.id);
      if (t) t.args += e.delta;
      break;
    }
    case "tool-result": {
      const t = tool(e.id);
      if (t) {
        t.result = stringify(e.result);
        t.status = "done";
        t.endedAt ??= now;
      }
      break;
    }
    case "step-start":
      push({ type: "step", name: e.name, status: "running", startedAt: now });
      break;
    case "step-end": {
      const step = parts.findLast(
        (p): p is StepPart => p.type === "step" && p.name === e.name && p.status === "running",
      );
      if (step) close([step], now);
      break;
    }
    case "subagent-start": {
      // A suspended sub-agent is announced again when resumed
      const sub = findSubagent(msg.parts, e.id);
      if (sub) {
        sub.status = "running";
        sub.endedAt = undefined;
      } else {
        const { id, name, description } = e;
        push({ type: "subagent", id, name, description, parts: [], status: "running", startedAt: now });
      }
      break;
    }
    case "subagent-end": {
      const sub = findSubagent(msg.parts, e.id);
      if (!sub) break;
      if (e.result !== undefined) sub.result = stringify(e.result);
      if (e.error) {
        sub.status = "error";
        sub.error = e.error;
      }
      close([sub], now);
      break;
    }
    case "activity": {
      const activity = parts.find((p): p is ActivityPart => p.type === "activity" && p.id === e.id);
      if (activity) activity.content = e.content;
      else push({ type: "activity", id: e.id, activityType: e.activityType, content: e.content });
      break;
    }
    case "state":
      msg.state = e.state;
      break;
    case "error":
      msg.error = e.message;
  }
}

const STORAGE_KEY = "light-chat-settings";

function loadSettings(): ChatSettings {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as ChatSettings;
  } catch {
    return {};
  }
}

const THEME_KEY = "light-chat-theme";

/** Theme picked by the user when the switch is enabled, otherwise the `theme` option */
function initTheme(options: ChatOptions): Theme {
  if (options.themeSwitch) {
    try {
      const saved = localStorage.getItem(THEME_KEY);
      if (saved === "auto" || saved === "light" || saved === "dark") return saved;
    } catch {
      // Storage unavailable
    }
  }
  return options.theme ?? "auto";
}

type SettingsOptions = NonNullable<ChatOptions["settings"]>;

/** Settings options normalized: enabled flags, selectable values and callbacks from the options */
function settingsConfig(config: SettingsOptions = {}) {
  const models = Array.isArray(config.models) ? config.models : (config.models?.values ?? []);
  const apply = (c: SettingsOptions[keyof SettingsOptions]) =>
    typeof c === "object" && !Array.isArray(c) ? c.apply : undefined;
  return {
    apiKey: !!config.apiKey,
    // Model names as strings or with their effort levels
    models: models.map((m): ModelOption => (typeof m === "string" ? { name: m } : m)),
    apply: { apiKey: apply(config.apiKey), model: apply(config.models), effort: config.effort?.apply },
  };
}

type SettingsConfig = ReturnType<typeof settingsConfig>;

/** Effort levels of a model, empty when it has none */
const effortLevels = (config: SettingsConfig, model?: string) =>
  config.models.find((m) => m.name === model)?.effort ?? [];

/** Effort kept when the model has this level, otherwise the model default, or the middle level */
function effortFor(config: SettingsConfig, model?: string, effort?: string) {
  const levels = effortLevels(config, model);
  if (!levels.length) return undefined;
  if (effort && levels.includes(effort)) return effort;
  const fallback = config.models.find((m) => m.name === model)?.defaultEffort;
  return fallback && levels.includes(fallback) ? fallback : levels[Math.floor(levels.length / 2)];
}

/** Saved settings, restricted to the enabled ones and to valid values */
function initSettings(config: SettingsConfig): ChatSettings {
  const saved = loadSettings();
  const names = config.models.map((m) => m.name);
  const model = names.length ? (saved.model && names.includes(saved.model) ? saved.model : names[0]) : undefined;
  return {
    apiKey: config.apiKey ? saved.apiKey : undefined,
    model,
    effort: effortFor(config, model, saved.effort),
  };
}

/** Conversation title: start of the first user message, or its first file name */
function titleOf(messages: Message[]) {
  const parts = messages.find((m) => m.role === "user")?.parts ?? [];
  const text = parts
    .map((p) => (p.type === "text" ? p.text : ""))
    .join(" ")
    .replace(/\s+/g, " ")
    .trim();
  const file = parts.find((p) => p.type === "file");
  return text.slice(0, 80) || (file?.type === "file" ? file.name : "") || "New conversation";
}

/** Messages of a conversation, kept in memory while it is open or streaming */
interface Thread {
  messages: Message[];
  streaming: boolean;
  /** Model and effort of the last message sent */
  model?: string;
  effort?: string;
}

/** Chat state and actions, used by the `Chat` component and to drive it from code */
export function createChat(options: ChatOptions) {
  if (!options.connector && !options.url) throw new Error("light-chat: provide a `url` or a `connector`");
  const firstId = uid();
  const [state, setState] = createStore({
    /** Open conversation and conversations streaming in the background, by id */
    threads: { [firstId]: { messages: [], streaming: false } } as Record<string, Thread>,
    conversationId: firstId,
    conversations: [] as ConversationSummary[],
    theme: initTheme(options),
    /** Messages of the open conversation */
    get messages(): Message[] {
      return this.threads[this.conversationId]?.messages ?? [];
    },
    /** Whether the open conversation is streaming a response */
    get streaming(): boolean {
      return this.threads[this.conversationId]?.streaming ?? false;
    },
  });
  const config = settingsConfig(options.settings);
  const [settings, setSettings] = createStore(initSettings(config));
  const connector = options.connector ?? new AgUiConnector({ url: options.url ?? "" });
  const history: HistoryStore | undefined =
    options.history === false
      ? undefined
      : options.history === true || !options.history
        ? new IndexedDBHistory()
        : options.history;
  // Responses being streamed by conversation id, `done` resolves once the response is saved
  const runs = new Map<string, { controller: AbortController; done: Promise<void> }>();

  const fail = (err: unknown) => options.onError?.(err instanceof Error ? err : new Error(String(err)));

  async function refreshList() {
    if (history) setState("conversations", await history.list());
  }

  // Saves run one after the other, so a slow early save can not overwrite a later one
  let saving = Promise.resolve();

  /** Save a conversation, a snapshot is sent so stores never hold live objects */
  function persist(id: string) {
    const thread = state.threads[id];
    if (!history || !thread?.messages.length) return saving;
    const messages = structuredClone(unwrap(thread.messages));
    const conversation = {
      id,
      title: titleOf(messages),
      messages,
      createdAt: messages[0].createdAt,
      updatedAt: new Date(),
      model: thread.model,
      effort: thread.effort,
    };
    saving = saving.then(async () => {
      try {
        await history.save(conversation);
        await refreshList();
      } catch (err) {
        fail(err);
      }
    });
    return saving;
  }

  /** Remove a conversation from memory, it stays in the history */
  const drop = (id: string) =>
    setState(
      "threads",
      produce((t) => delete t[id]),
    );

  /** Show a conversation, the one left is kept in memory only while it streams */
  function show(id: string, thread: Omit<Thread, "streaming"> = { messages: [] }) {
    const prev = state.conversationId;
    if (id === prev) return;
    if (!state.threads[id]) setState("threads", id, { ...thread, streaming: false });
    setState("conversationId", id);
    if (!state.threads[prev]?.streaming) drop(prev);
    // Without history the conversation left can not be reopened, its response is stopped
    else if (!history) runs.get(prev)?.controller.abort();
    // The model last used in the conversation is picked again, a new conversation keeps the current one.
    // Not saved in localStorage, which keeps the model picked by the user for new chats
    const { model, effort } = state.threads[id];
    if (model && config.models.some((m) => m.name === model)) {
      setSettings("model", model);
      setSettings("effort", effortFor(config, model, effort));
    }
  }

  async function send(text: string, files: FilePart[] = []) {
    text = text.trim();
    if ((!text && !files.length) || state.streaming) return;
    // The response keeps streaming into its conversation when another one is opened
    const id = state.conversationId;
    let finished!: () => void;
    const ctrl = new AbortController();
    runs.set(id, { controller: ctrl, done: new Promise((resolve) => (finished = resolve)) });
    const parts: Part[] = text ? [...files, { type: "text", text }] : files;
    setState("threads", id, "messages", (m) => [...m, newMessage("user", parts)]);
    const messages = [...unwrap(state.threads[id].messages)];
    setState("threads", id, "messages", (m) => [...m, newMessage("assistant", [])]);
    setState("threads", id, { model: settings.model, effort: settings.effort });
    void persist(id);
    const i = state.threads[id].messages.length - 1;
    setState("threads", id, "streaming", true);
    const ctx = { messages, settings: { ...settings }, apply: config.apply, signal: ctrl.signal, threadId: id };
    const events = connector.stream(ctx)[Symbol.asyncIterator]();
    // Race each event against abort, so stop() is immediate even if a connector ignores the signal
    const aborted = new Promise<never>((_, reject) =>
      ctrl.signal.addEventListener("abort", () => reject(ctrl.signal.reason)),
    );
    aborted.catch(() => {});
    try {
      for (;;) {
        const { value, done } = await Promise.race([events.next(), aborted]);
        if (done) break;
        setState(
          "threads",
          id,
          "messages",
          i,
          produce((m) => apply(m, value)),
        );
      }
    } catch (err) {
      if (!ctrl.signal.aborted) {
        const error = err instanceof Error ? err : new Error(String(err));
        setState("threads", id, "messages", i, "error", error.message);
        options.onError?.(error);
      }
    } finally {
      void events.return?.();
      // Tools without result (client-side or interrupted) and open steps are considered done when the stream ends
      const end = Date.now();
      setState(
        "threads",
        id,
        "messages",
        i,
        produce((m) => {
          m.endedAt = end;
          close(m.parts, end);
        }),
      );
      setState("threads", id, "streaming", false);
      await persist(id);
      runs.delete(id);
      // A conversation finished in the background is reloaded from the history when opened
      if (id !== state.conversationId) drop(id);
      finished();
    }
  }

  function rate(id: string, rating: Exclude<Rating, null>) {
    const i = state.messages.findIndex((m) => m.id === id);
    if (i < 0) return;
    // Clicking the active rating again clears it
    const next = state.messages[i].rating === rating ? null : rating;
    setState("threads", state.conversationId, "messages", i, "rating", next);
    options.onRate?.(unwrap(state.messages[i]), next);
    void persist(state.conversationId);
  }

  /** Send a rating and its comment to `onFeedback`, the rating is kept on the message once it succeeded */
  async function sendFeedback(id: string, rating: Feedback["rating"], comment: string) {
    const conversationId = state.conversationId;
    const { messages, model, effort } = unwrap(state.threads[conversationId]);
    const i = messages.findIndex((m) => m.id === id);
    if (i < 0) return;
    await options.onFeedback?.({ rating, comment, message: messages[i], messages, conversationId, model, effort });
    // The conversation may have been closed from code in the meantime
    if (!state.threads[conversationId]) return;
    setState("threads", conversationId, "messages", i, "rating", rating);
    options.onRate?.(unwrap(state.threads[conversationId].messages[i]), rating);
    void persist(conversationId);
  }

  function setSetting<K extends keyof ChatSettings>(key: K, value: ChatSettings[K]) {
    setSettings(key, value);
    // Effort levels depend on the model, the current level is kept when the new model has it
    if (key === "model") setSettings("effort", effortFor(config, value, settings.effort));
    try {
      // Merge with saved values, so settings disabled in this chat are kept
      const enabled = Object.entries(settings).filter(([, v]) => v !== undefined);
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...loadSettings(), ...Object.fromEntries(enabled) }));
    } catch {
      // Storage unavailable (private mode, blocked), settings still apply to this session
    }
  }

  function setTheme(theme: Theme) {
    setState("theme", theme);
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch {
      // Storage unavailable, the theme still applies to this session
    }
  }

  /** Stop the response of the open conversation */
  const stop = () => runs.get(state.conversationId)?.controller.abort();

  /** Stop the responses of all conversations, e.g. when the chat is unmounted */
  const stopAll = () => runs.forEach((r) => r.controller.abort());

  /** Send an MCP request of a widget to its server through the connector */
  async function mcpRequest(request: McpRequest) {
    if (!connector.mcpRequest) throw new Error("The connector does not support MCP requests from widgets");
    return connector.mcpRequest(request, {
      settings: { ...settings },
      apply: config.apply,
      threadId: state.conversationId,
    });
  }

  /** Save the context a widget gives to the model, sent with the next requests */
  function setWidgetContext(activityId: string, context: unknown) {
    const id = state.conversationId;
    const i = state.messages.findIndex((m) => findActivity(m.parts, activityId));
    if (i < 0) return;
    setState(
      "threads",
      id,
      "messages",
      i,
      produce((m) => (findActivity(m.parts, activityId)!.context = context)),
    );
    // Saved with the response when it is streaming
    if (!state.streaming) void persist(id);
  }

  // Only the last conversation opened is shown when an earlier one loads after it
  let opening = 0;

  /** Start a new empty conversation */
  async function newConversation() {
    opening++;
    show(uid());
  }

  async function openConversation(id: string) {
    if (!history || id === state.conversationId) return;
    const run = ++opening;
    // A conversation streaming in the background is already in memory, more recent than the history
    if (state.threads[id]) return show(id);
    try {
      const conversation = await history.get(id);
      if (!conversation || run !== opening) return;
      // Dates may come back as strings from custom stores
      const messages = conversation.messages.map((m) => ({ ...m, createdAt: new Date(m.createdAt) }));
      show(id, { messages, model: conversation.model, effort: conversation.effort });
    } catch (err) {
      fail(err);
    }
  }

  async function deleteConversation(id: string) {
    if (!history) return;
    if (id === state.conversationId) await newConversation();
    // Stop its response, and wait for queued saves that would bring the conversation back
    runs.get(id)?.controller.abort();
    await runs.get(id)?.done;
    await saving;
    try {
      await history.delete(id);
      await refreshList();
    } catch (err) {
      fail(err);
    }
  }

  refreshList().catch(fail);

  return {
    state,
    settings,
    config,
    /** Effort levels of the picked model */
    effortLevels: () => effortLevels(config, settings.model),
    options,
    history,
    send,
    stop,
    stopAll,
    rate,
    sendFeedback,
    mcpRequest,
    setWidgetContext,
    setSetting,
    setTheme,
    newConversation,
    openConversation,
    deleteConversation,
  };
}
