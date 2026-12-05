/** Store preview file contents in IndexedDB, separately from the small localStorage catalogue. No network upload occurs. */
async function fileStore() {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open('nex-preview-files', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('files');
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(new Error('无法打开浏览器文件存储'));
  });
}

/** Complete the transaction before reporting success; reject quota/storage failures. */
export async function saveFile(id: string, file: File): Promise<void> {
  const database = await fileStore();
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = database.transaction('files', 'readwrite');
      transaction.objectStore('files').put(file, id);
      transaction.oncomplete = () => resolve();
      transaction.onabort = () => reject(new Error('文件未保存，请检查浏览器存储空间'));
      transaction.onerror = () => reject(new Error('无法保存文件'));
    });
  } finally {
    database.close();
  }
}

/** Read a stored file for editing, downloading or saving an output to personal space. */
export async function readFile(id: string): Promise<Blob> {
  const database = await fileStore();
  try {
    const blob = await new Promise<Blob | undefined>((resolve, reject) => {
      const request = database.transaction('files').objectStore('files').get(id);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(new Error('无法读取文件'));
    });
    if (!blob) {
      throw new Error('当前浏览器没有这份文件的内容');
    }
    return blob;
  } finally {
    database.close();
  }
}

/** Download only actual stored content. */
export async function downloadFile(id: string, name: string): Promise<void> {
  const blob = await readFile(id);
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
