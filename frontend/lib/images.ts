/** Read an explicitly selected image for local preview. No upload or third-party request is made. */
export function readPreviewImage(file: File): Promise<string> {
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
    return Promise.reject(new Error('请选择 PNG、JPEG 或 WebP 图片'));
  }
  if (file.size > 2 * 1024 * 1024) {
    return Promise.reject(new Error('请选择不超过 2 MB 的图片'));
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () =>
      typeof reader.result === 'string'
        ? resolve(reader.result)
        : reject(new Error('图片读取失败'));
    reader.onerror = () => reject(new Error('图片读取失败，请重新选择'));
    reader.readAsDataURL(file);
  });
}
