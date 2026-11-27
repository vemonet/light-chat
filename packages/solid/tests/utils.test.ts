import { expect, test } from "vite-plus/test";
import { applyPatch, schemaType, toolFields, unwrap } from "../src/utils.ts";

test("applyPatch applies JSON Patch operations to a copy", () => {
  const doc = { a: { b: 1 }, list: [1, 2], "x/y": 0 };
  const out = applyPatch(doc, [
    { op: "add", path: "/list/1", value: 9 },
    { op: "add", path: "/list/-", value: 3 },
    { op: "replace", path: "/a/b", value: 2 },
    { op: "remove", path: "/x~1y" },
    { op: "copy", from: "/a", path: "/c" },
    { op: "move", from: "/list/0", path: "/first" },
    { op: "test", path: "/a/b", value: 2 },
  ]);
  expect(out).toEqual({ a: { b: 2 }, c: { b: 2 }, list: [9, 2, 3], first: 1 });
  expect(doc).toEqual({ a: { b: 1 }, list: [1, 2], "x/y": 0 });
  expect(applyPatch(doc, [{ op: "replace", path: "", value: [1] }])).toEqual([1]);
});

test("schemaType gives a short type for a JSON schema", () => {
  expect(schemaType({ type: "string" })).toBe("string");
  expect(schemaType({ type: "array", items: { type: "integer" } })).toBe("integer[]");
  expect(schemaType({ type: "array" })).toBe("any[]");
  expect(schemaType({ enum: ["a", "b"] })).toBe('"a" | "b"');
  expect(schemaType({ anyOf: [{ type: "string" }, { type: "null" }] })).toBe("string | null");
  expect(schemaType({ type: "array", items: { anyOf: [{ type: "string" }, { type: "number" }] } })).toBe(
    "(string | number)[]",
  );
  expect(schemaType({ $ref: "#/$defs/Protein" })).toBe("Protein");
  expect(schemaType(undefined)).toBe("");
});

test("toolFields lists the fields of a schema with their term, then the terms of nested fields", () => {
  const schema = {
    type: "object",
    properties: { city: { type: "string", description: "Name" }, unit: { enum: ["c", "f"], default: "c" } },
    required: ["city"],
  };
  const place = { id: "edam:data_2732", label: "Geographic location" };
  const id = { id: "edam:data_0842", label: "Identifier" };
  expect(
    toolFields(schema, [
      { name: "city", data: place },
      { name: "items.id", data: id },
    ]),
  ).toEqual([
    { name: "city", type: "string", required: true, description: "Name", default: undefined, term: place },
    { name: "unit", type: '"c" | "f"', required: false, description: undefined, default: '"c"', term: undefined },
    { name: "items.id", type: "", required: false, term: id },
  ]);
  expect(toolFields(undefined)).toEqual([]);
});

test("unwrap joins the lines of a paragraph, and keeps lists, indented lines and blank lines", () => {
  expect(unwrap("Show a network\nto the user.\n\nArgs:\n    a: first\n    b: second\n- one\n- two\n")).toBe(
    "Show a network to the user.\n\nArgs:\n    a: first\n    b: second\n- one\n- two",
  );
});
