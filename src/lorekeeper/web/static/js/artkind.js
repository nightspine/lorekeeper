// How an entry's picture is framed, by what the entry is. Dependency-free (tested by tests/js/run_artkind.mjs).
//
// The wire kinds stay plate | event | comic | portrait | place | thing: a group is still kind "portrait" on the wire and in
// records, and the server chooses the frame from the entity's type (`art.frame_for`). These mirror `art.frame_for` and
// `art.shape_for`, so the sheet starts on the shape the server would choose and names a group's pictures as pictures.

/** The entity type an entry picture is drawn as (an index's `type` → the wire kind). */
export const KIND_OF_TYPE = { person: "portrait", creature: "portrait", group: "portrait", place: "place", object: "thing" };
/** The default shape of each kind, before the entry's type is known. */
export const SHAPE_OF = { plate: "landscape", event: "landscape", comic: "portrait", portrait: "portrait", face: "portrait", place: "landscape", thing: "landscape" };
const SCENE_KINDS = new Set(["plate", "event", "comic"]);

/** The frame a picture of this kind and type gets: "bust" (a person, an unknown type or none), "creature", "group" (a
 *  group, and any other type that reaches a portrait), "place", "thing", or "scene"; null for an unknown kind. */
export function frameFor(kind, type) {
  if (SCENE_KINDS.has(kind)) return "scene";
  if (kind === "place" || kind === "thing") return kind;
  if (kind !== "portrait") return null;
  if (type == null || type === "" || type === "person") return "bust";
  return type === "creature" ? "creature" : "group";
}

/** The sheet's default shape: portrait for a person (or an unknown type), square for a creature, landscape for a group
 *  and any other type framed as one, else the kind's own. */
export function shapeFor(kind, type) {
  const frame = frameFor(kind, type);
  if (frame === "creature") return "square";
  if (frame === "group") return "landscape";
  return SHAPE_OF[kind] || "landscape";
}

/** What the person reads one of this entry's pictures as: "portrait" for a person or creature, else "picture" (a group's
 *  pictures are never called portraits). */
export function pictureNoun(type) {
  return type === "person" || type === "creature" ? "portrait" : "picture";
}
