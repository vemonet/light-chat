import type { JsonSchema, McpParamTerm, McpTerm } from "./types.ts";

export const uid = () => Math.random().toString(36).slice(2, 12);

/** Readable tool name: get_weather or getWeather become "Get weather" */
export const humanize = (name: string) => {
  const words = name
    .replace(/([a-z0-9])([A-Z])/g, (_, a: string, b: string) => `${a} ${b.toLowerCase()}`)
    .replace(/[_-]+/g, " ")
    .trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
};

export interface PatchOperation {
  op: "add" | "remove" | "replace" | "move" | "copy" | "test";
  path: string;
  from?: string;
  value?: unknown;
}

/** Apply a JSON Patch (RFC 6902) to a copy of `doc`. `test` operations are ignored */
export function applyPatch<T>(doc: T, ops: PatchOperation[]): T {
  let root: any = structuredClone(doc);
  // JSON Pointer to keys: "/a/b~1c" -> ["a", "b/c"]
  const keysOf = (pointer: string) =>
    pointer
      .split("/")
      .slice(1)
      .map((k) => k.replace(/~1/g, "/").replace(/~0/g, "~"));
  const get = (keys: string[]) => keys.reduce((o, k) => o?.[k], root);
  const remove = (keys: string[]) => {
    const parent = get(keys.slice(0, -1));
    const key = keys[keys.length - 1];
    if (Array.isArray(parent)) parent.splice(Number(key), 1);
    else if (parent) delete parent[key];
  };
  // Add inserts in arrays, replace overwrites. "-" appends to an array
  const put = (keys: string[], value: unknown, insert: boolean) => {
    if (!keys.length) return void (root = value);
    const parent = get(keys.slice(0, -1));
    const key = keys[keys.length - 1];
    if (Array.isArray(parent)) {
      if (key === "-") parent.push(value);
      else parent.splice(Number(key), insert ? 0 : 1, value);
    } else if (parent) parent[key] = value;
  };
  for (const { op, path, from, value } of ops) {
    const keys = keysOf(path);
    if (op === "remove") remove(keys);
    else if (op === "add" || op === "replace") put(keys, structuredClone(value), op === "add");
    else if (op === "move" || op === "copy") {
      const source = keysOf(from ?? "");
      const moved = structuredClone(get(source));
      if (op === "move") remove(source);
      put(keys, moved, true);
    }
  }
  return root;
}

/**
 * Text without the line breaks inside its paragraphs, e.g. the description of a tool from a docstring wrapped at a
 * line width. Kept: blank lines, lines indented or starting a list item, and the line after a colon
 */
export const unwrap = (text: string) => text.trim().replace(/([^\n:])\n(?![\s\-*\d])/g, "$1 ");

/** Short type of a JSON schema, e.g. `string`, `integer[]`, `"a" | "b"` or `string | null` */
export function schemaType(schema: JsonSchema | undefined): string {
  if (!schema) return "";
  if (schema.enum) return schema.enum.map((v) => JSON.stringify(v)).join(" | ");
  if (schema.const !== undefined) return JSON.stringify(schema.const);
  const union = schema.anyOf ?? schema.oneOf;
  if (union) return [...new Set(union.map(schemaType).filter(Boolean))].join(" | ");
  if (Array.isArray(schema.type)) return schema.type.join(" | ");
  if (schema.type === "array") {
    const items = schemaType(schema.items) || "any";
    return `${items.includes(" | ") ? `(${items})` : items}[]`;
  }
  // Name of a referenced definition, e.g. `Protein` for `#/$defs/Protein`
  return schema.type ?? schema.$ref?.split("/").pop() ?? "";
}

/** Argument or result field of a tool, from its JSON schema and the term for its data type */
export interface ToolField {
  name: string;
  type: string;
  required: boolean;
  description?: string;
  /** Default value as JSON */
  default?: string;
  term?: McpTerm;
}

/**
 * Fields of the JSON schema of the arguments or result of a tool, with the term given for each. Terms of fields the
 * schema does not list at its top level, e.g. nested ones named by their path, follow with only their term
 */
export function toolFields(schema: JsonSchema | undefined, terms: McpParamTerm[] = []): ToolField[] {
  const properties = schema?.properties ?? {};
  const required = new Set(schema?.required);
  const termOf = new Map(terms.map((t) => [t.name, t.data]));
  const fields = Object.entries(properties).map(([name, s]) => ({
    name,
    type: schemaType(s),
    required: required.has(name),
    description: s.description,
    default: s.default === undefined ? undefined : JSON.stringify(s.default),
    term: termOf.get(name),
  }));
  const nested = terms.filter((t) => !(t.name in properties));
  return [...fields, ...nested.map((t) => ({ name: t.name, type: "", required: false, term: t.data }))];
}
