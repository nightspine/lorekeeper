// Which address Home opens for a book. The Reading list keeps the index key the device opened last, but a book can
// have several versions (indexes built from the same edition text, so a word fraction `p` means the same place in
// each) and the catalog's default may have changed since. Dependency-free.

/** The book's default version, else its first. */
export const defaultVersion = (book) => (book?.versions || []).find((v) => v.isDefault) || (book?.versions || [])[0] || null;

/** The Reading entry's address with only its index key (`i=`) swapped for the book's default version; p, fin, tab and
 *  the rest stay. Catalog versions of one book are matched to it by edition text hash, so they share positions. An
 *  entry that is not one of the book's versions, has no default to point at or has no `i=` is returned unchanged. */
export function currentHash(book, entry) {
  const hash = entry?.hash;
  const d = defaultVersion(book);
  if (!hash || !d || d.key === entry.key) return hash;
  if (!(book.versions || []).some((v) => v.key === entry.key)) return hash;
  const q = hash.indexOf("?");
  if (q < 0) return hash;
  const params = new URLSearchParams(hash.slice(q + 1));
  if (!params.has("i")) return hash;
  params.set("i", d.key);
  return `${hash.slice(0, q)}?${params}`;
}
