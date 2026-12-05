'use client';

import { useRef, useState, type ReactNode } from 'react';

/** Accessible local file picker and drop target; rejected files never reach the record writer. */
export function Dropzone({
  children,
  onDrop,
  onReject,
  maxSize,
  'aria-label': label,
}: {
  children: ReactNode;
  onDrop: (files: File[]) => void;
  onReject: () => void;
  maxSize: number;
  'aria-label': string;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const accept = (files: File[]) => {
    const valid = files.filter((file) => file.size <= maxSize);
    if (valid.length !== files.length) {
      onReject();
    }
    if (valid.length) {
      onDrop(valid);
    }
  };
  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        onChange={(event) => {
          accept(Array.from(event.currentTarget.files ?? []));
          event.currentTarget.value = '';
        }}
      />
      <button
        type="button"
        className="nex-dropzone"
        aria-label={label}
        data-dragging={dragging}
        onClick={() => input.current?.click()}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          accept(Array.from(event.dataTransfer.files));
        }}
      >
        {children}
      </button>
    </>
  );
}
