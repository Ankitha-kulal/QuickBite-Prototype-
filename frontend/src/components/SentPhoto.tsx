import { useEffect, useRef, useState } from "react";

import { ApiError, fetchAttachment } from "../api";
import { CloseIcon } from "./icons";

interface Props {
  token: string;
  attachmentId: string;
  /** Position in its message, from 1. */
  number: number;
  onUnauthorized: () => void;
  base?: "/ai/v1" | "/internal/ai";
  /** Describes the image; "Photo N you sent" by default. */
  alt?: string;
}

/** A photo the customer sent. It needs the token, so it is shown from a blob URL. */
export function SentPhoto(props: Props) {
  const { token, attachmentId, number, onUnauthorized, base = "/ai/v1" } = props;
  const alt = props.alt ?? `Photo ${number} you sent`;
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    let stopped = false;
    let created: string | null = null;
    let timer: ReturnType<typeof setTimeout>;

    async function load() {
      try {
        const blob = await fetchAttachment(token, attachmentId, base);
        if (stopped) return;
        created = URL.createObjectURL(blob);
        setUrl(created);
      } catch (cause) {
        if (stopped) return;
        const failure = cause instanceof ApiError ? cause : null;
        if (failure?.status === 401) onUnauthorized();
        else if (failure?.retryAfter != null) timer = setTimeout(load, failure.retryAfter * 1000);
        else setFailed(true);
      }
    }

    void load();
    return () => {
      stopped = true;
      clearTimeout(timer);
      if (created) URL.revokeObjectURL(created);
    };
  }, [token, attachmentId, base, onUnauthorized]);

  if (failed) return <span className="sent-photo">Photo {number} could not be loaded</span>;
  if (!url) return <span className="sent-photo">Loading photo {number}...</span>;

  return (
    <>
      <button
        type="button"
        className="sent-photo"
        aria-label={`Enlarge photo ${number}`}
        onClick={() => dialog.current?.showModal()}
      >
        <img src={url} alt={alt} onError={() => setFailed(true)} />
      </button>
      {/* Escape and a click outside the photo close it too. */}
      <dialog
        ref={dialog}
        className="viewer"
        aria-label={`Photo ${number}`}
        onClick={(event) => event.target === event.currentTarget && event.currentTarget.close()}
      >
        <button
          type="button"
          className="icon-button"
          aria-label="Close photo"
          onClick={() => dialog.current?.close()}
        >
          <CloseIcon />
        </button>
        <img src={url} alt={`${alt}, enlarged`} />
      </dialog>
    </>
  );
}
