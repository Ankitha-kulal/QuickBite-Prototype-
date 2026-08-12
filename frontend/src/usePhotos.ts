import { useCallback, useEffect, useRef, useState } from "react";

import { uuid } from "./uuid";

export const PHOTO_TYPES = ["image/jpeg", "image/png", "image/webp"];
export const PHOTO_MAX_BYTES = 5 * 1024 * 1024;
/** The contract names no limit; this is the backend's. */
export const PHOTO_LIMIT = 5;

export interface Photo {
  /** Identifies the photo in this tab; not sent to the server. */
  key: string;
  name: string;
  /** Set once uploaded, so a retry does not upload again. */
  attachmentId: string | null;
  /** Both missing when the upload was restored after a reload. */
  file?: File;
  url?: string;
}

const release = (photo: Photo) => photo.url && URL.revokeObjectURL(photo.url);

export function usePhotos(restored: Photo[]) {
  const [photos, setPhotos] = useState(restored);
  const latest = useRef(photos);
  latest.current = photos;
  /** Taken out of the composer by a send that is still running. */
  const inFlight = useRef<Photo[]>([]);

  useEffect(
    () => () => {
      latest.current.forEach(release);
      inFlight.current.forEach(release);
    },
    [],
  );

  /** Returns why some files were left out, or null. */
  const add = useCallback((files: File[]) => {
    const added: Photo[] = [];
    const problems: string[] = [];
    for (const file of files) {
      if (!PHOTO_TYPES.includes(file.type)) {
        problems.push(`${file.name} is not a JPEG, PNG or WebP photo.`);
      } else if (file.size > PHOTO_MAX_BYTES) {
        problems.push(`${file.name} is larger than 5 MB.`);
      } else if (latest.current.length + added.length >= PHOTO_LIMIT) {
        problems.push(`A message can have at most ${PHOTO_LIMIT} photos.`);
        break;
      } else {
        const url = URL.createObjectURL(file);
        added.push({ key: uuid(), name: file.name, attachmentId: null, file, url });
      }
    }
    setPhotos((current) => [...current, ...added]);
    return problems.length > 0 ? problems.join(" ") : null;
  }, []);

  const remove = useCallback((key: string) => {
    latest.current.filter((p) => p.key === key).forEach(release);
    setPhotos((current) => current.filter((p) => p.key !== key));
  }, []);

  /** Empties the composer for a send. Finish with `restore` or `discard`. */
  const take = useCallback(() => {
    inFlight.current = latest.current.map((p) => ({ ...p }));
    setPhotos([]);
    return inFlight.current;
  }, []);

  const restore = useCallback(() => {
    setPhotos(inFlight.current);
    inFlight.current = [];
  }, []);

  const discard = useCallback(() => {
    inFlight.current.forEach(release);
    inFlight.current = [];
  }, []);

  return { photos, add, remove, take, restore, discard };
}
