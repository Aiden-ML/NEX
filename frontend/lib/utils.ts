import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

/** Merge shadcn utility variants while allowing each product surface to override its defaults. */
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
