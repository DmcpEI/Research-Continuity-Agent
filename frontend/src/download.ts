/** Hands a file made here to the browser, to keep where it keeps downloads. */
export function download(file: Blob, name: string) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(file);
  link.download = name;
  link.click();
  // The browser has taken the file by then; without this it stays in memory.
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}
