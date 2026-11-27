import { createResource, createSignal, For, onCleanup, onMount, Show, type JSX } from "solid-js";
import type { McpServerInfo, McpTerm, McpToolInfo } from "../types.ts";
import { humanize, toolFields, unwrap, type ToolField } from "../utils.ts";
import { ChevronIcon, PlugIcon } from "./icons.tsx";
import { Popover } from "./Settings.tsx";
import { Tooltip } from "./Tooltip.tsx";

// Space between a panel and the one it opens from, and kept from the viewport edges
const GAP = 4;
const MARGIN = 8;
// Width of the details of a tool (`.lc-tool` in styles.css), kept free next to the list of tools
const DETAILS_WIDTH = 380;
// Hover time before another row replaces the open panel, so the pointer can cross rows on its way to the panel
const INTENT = 150;
// Time the panels stay open once the pointer left them, to cross the space between two panels
const LEAVE = 300;

/** Servers given as is, or fetched from a URL returning `{ mcpServers }`, their URLs made absolute against it */
async function loadServers(source: McpServerInfo[] | string): Promise<McpServerInfo[]> {
  if (typeof source !== "string") return source;
  try {
    const base = new URL(source, location.href);
    const res = await fetch(base);
    if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
    const { mcpServers = [] } = (await res.json()) as { mcpServers?: McpServerInfo[] };
    return mcpServers.map((s) => (s.url ? { ...s, url: new URL(s.url, base).href } : s));
  } catch (e) {
    // No button rather than an error, the list is only informative
    console.warn("Failed to load the MCP servers", e);
    return [];
  }
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
/** Number of tools of a server, given as a number or as the list of its tools, null when it is unavailable */
const toolCount = (s: McpServerInfo) => (Array.isArray(s.tools) ? s.tools.length : (s.tools ?? null));
const toolList = (s: McpServerInfo) => (Array.isArray(s.tools) && s.tools.length ? s.tools : undefined);

/**
 * Panel in the top layer, so it is not clipped by the chat: on the right of the panel `beside` when it fits with the
 * `reserve` width of the panel it opens, else on its left, its top at the one of `row`, kept inside the viewport
 */
function Flyout(props: {
  beside: HTMLElement;
  row: HTMLElement;
  class: string;
  label: string;
  reserve?: number;
  /** Called with the panel, to open another one beside it */
  ref?: (panel: HTMLElement) => void;
  children: JSX.Element;
}) {
  let panel!: HTMLDivElement;
  onMount(() => {
    props.ref?.(panel);
    panel.showPopover();
    const b = props.beside.getBoundingClientRect();
    const p = panel.getBoundingClientRect();
    const right = innerWidth - b.right;
    const need = p.width + GAP + MARGIN + (props.reserve ?? 0);
    // The side with the most room when it fits on none
    const onRight = right >= need || (b.left < need && right >= b.left);
    const x = onRight ? b.right + GAP : b.left - GAP - p.width;
    const y = props.row.getBoundingClientRect().top - parseFloat(getComputedStyle(panel).paddingTop);
    panel.style.left = `${Math.max(MARGIN, Math.min(x, innerWidth - p.width - MARGIN))}px`;
    panel.style.top = `${Math.max(MARGIN, Math.min(y, innerHeight - p.height - MARGIN))}px`;
  });
  return (
    <div ref={panel} class={`lc-flyout ${props.class}`} role="group" aria-label={props.label} popover="manual">
      {props.children}
    </div>
  );
}

/** Terms of a tool as chips, their identifier shown on hover */
function Terms(props: { label: string; terms?: McpTerm[] }) {
  return (
    <Show when={props.terms?.length}>
      <section>
        <h4>{props.label}</h4>
        <div class="lc-tool-chips">
          <For each={props.terms}>{(t) => <span title={t.id}>{t.label ?? t.id}</span>}</For>
        </div>
      </section>
    </Show>
  );
}

/** Arguments or result fields of a tool: name, type, term for the data type, and description */
function Fields(props: { label: string; fields: ToolField[]; required?: boolean }) {
  return (
    <Show when={props.fields.length}>
      <section>
        <h4>{props.label}</h4>
        <ul class="lc-tool-fields">
          <For each={props.fields}>
            {(f) => (
              <li>
                <code>{f.name}</code>
                <Show when={f.type}>
                  <span class="lc-tool-type">{f.type}</span>
                </Show>
                <Show when={props.required && f.required}>
                  <span class="lc-tool-type">required</span>
                </Show>
                <Show when={f.default !== undefined}>
                  <span class="lc-tool-type">default {f.default}</span>
                </Show>
                <Show when={f.term}>
                  {(t) => (
                    <span class="lc-tool-term" title={t().id}>
                      {t().label ?? t().id}
                    </span>
                  )}
                </Show>
                <Show when={f.description}>
                  <p>{f.description}</p>
                </Show>
              </li>
            )}
          </For>
        </ul>
      </section>
    </Show>
  );
}

/** Everything known of a tool: description, hints, terms describing it, arguments and result fields */
function ToolDetails(props: { tool: McpToolInfo }) {
  const hints = () => {
    const a = props.tool.annotations ?? {};
    return [
      props.tool._meta?.ui?.resourceUri && "Interactive view",
      a.readOnlyHint && "Read-only",
      a.destructiveHint && "Destructive",
      a.idempotentHint && "Idempotent",
      a.openWorldHint && "Open world",
    ].filter(Boolean) as string[];
  };
  return (
    <>
      {/* Not a `header` element, which pages often style */}
      <div class="lc-tool-name">
        <strong>{props.tool.title ?? humanize(props.tool.name)}</strong>
        <code>{props.tool.name}</code>
      </div>
      <Show when={hints().length}>
        <div class="lc-tool-chips lc-tool-hints">
          <For each={hints()}>{(h) => <span>{h}</span>}</For>
        </div>
      </Show>
      <Show when={props.tool.description}>{(text) => <p>{unwrap(text())}</p>}</Show>
      <Terms label="Topics" terms={props.tool.topics} />
      <Terms label="Formats" terms={props.tool.formats} />
      <Fields label="Arguments" fields={toolFields(props.tool.inputSchema, props.tool.inputs)} required />
      <Fields label="Returns" fields={toolFields(props.tool.outputSchema, props.tool.outputs)} />
    </>
  );
}

/** Row of a list opening a panel when hovered, focused or clicked */
type Opened<T> = { item: T; row: HTMLElement };

/** Servers with their number of tools. Hovering a server lists its tools on the side, hovering a tool its details */
function ServerList(props: { servers: McpServerInfo[] }) {
  const [server, setServer] = createSignal<Opened<McpServerInfo>>();
  const [tool, setTool] = createSignal<Opened<McpToolInfo>>();
  let root!: HTMLDivElement;
  let toolsPanel: HTMLElement | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  onCleanup(() => clearTimeout(timer));

  const openServer = (s: McpServerInfo, row: HTMLElement) => {
    if (server()?.item === s) return;
    setTool();
    setServer(toolList(s) ? { item: s, row } : undefined);
  };
  const openTool = (t: McpToolInfo, row: HTMLElement) => tool()?.item !== t && setTool({ item: t, row });
  /** Open now when no panel of this level is open, after the pointer stayed on the row otherwise */
  const hover = (open: () => void, opened: boolean) => {
    clearTimeout(timer);
    if (opened) timer = setTimeout(open, INTENT);
    else open();
  };
  const now = (open: () => void) => {
    clearTimeout(timer);
    open();
  };
  /** Close the panels once the pointer left the popover and the panels, which are its descendants */
  const leave = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      setTool();
      setServer();
    }, LEAVE);
  };

  const total = () => props.servers.reduce((sum, s) => sum + (toolCount(s) ?? 0), 0);
  return (
    <div class="lc-servers" ref={root} onPointerEnter={() => clearTimeout(timer)} onPointerLeave={leave}>
      <span class="lc-field-label">
        MCP servers <span class="lc-field-value">{plural(total(), "tool")}</span>
      </span>
      <ul>
        <For each={props.servers}>
          {(s) => (
            <li
              class="lc-server"
              classList={{ "lc-off": toolCount(s) == null, "lc-on": server()?.item === s }}
              tabindex={toolList(s) ? 0 : undefined}
              onPointerEnter={(e) => {
                const row = e.currentTarget;
                hover(() => openServer(s, row), !!server());
              }}
              onFocus={(e) => now(() => openServer(s, e.currentTarget))}
              onClick={(e) => now(() => openServer(s, e.currentTarget))}
            >
              <span class="lc-server-dot" />
              <span class="lc-server-id">{humanize(s.id)}</span>
              <span class="lc-server-tools">
                {toolCount(s) == null ? "unavailable" : plural(toolCount(s)!, "tool")}
              </span>
              <Show when={toolList(s)}>
                <ChevronIcon />
              </Show>
              {/* Selected in one click, to add the server to another MCP client */}
              <Show when={s.url}>
                <Tooltip label={s.url} truncated>
                  <span class="lc-server-url">{s.url}</span>
                </Tooltip>
              </Show>
            </li>
          )}
        </For>
      </ul>
      {/* Tools of the hovered server, next to the popover */}
      <Show when={server()} keyed>
        {({ item: s, row }) => (
          <Flyout
            beside={root.parentElement!}
            row={row}
            class="lc-tools"
            label={`Tools of ${humanize(s.id)}`}
            reserve={DETAILS_WIDTH + GAP}
            ref={(el) => (toolsPanel = el)}
          >
            <ul>
              <For each={toolList(s)}>
                {(t) => (
                  <li
                    classList={{ "lc-on": tool()?.item === t }}
                    tabindex="0"
                    onPointerEnter={(e) => {
                      const row = e.currentTarget;
                      hover(() => openTool(t, row), !!tool());
                    }}
                    onFocus={(e) => now(() => openTool(t, e.currentTarget))}
                    onClick={(e) => now(() => openTool(t, e.currentTarget))}
                  >
                    {t.name}
                  </li>
                )}
              </For>
            </ul>
          </Flyout>
        )}
      </Show>
      {/* Details of the hovered tool, next to the list of tools */}
      <Show when={tool()} keyed>
        {({ item: t, row }) => (
          <Flyout beside={toolsPanel!} row={row} class="lc-tool" label={`Tool ${t.name}`}>
            <ToolDetails tool={t} />
          </Flyout>
        )}
      </Show>
    </div>
  );
}

/** Button listing the MCP servers of the agent with their tools, hidden when there are none */
export function McpServersSetting(props: { source: McpServerInfo[] | string }) {
  const [servers] = createResource(() => props.source, loadServers);
  return (
    <Show when={servers()?.length}>
      <Popover label="MCP servers" trigger={<PlugIcon />}>
        {() => <ServerList servers={servers()!} />}
      </Popover>
    </Show>
  );
}
