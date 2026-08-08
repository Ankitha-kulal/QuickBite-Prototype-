import { useCallback, useEffect, useRef, useState } from "react";

import {
  ApiError,
  listMessages,
  sendMessage,
  TIMED_OUT,
  uploadPhoto,
  type Message,
  type Status,
} from "./api";
import { loadDraft, saveDraft, type Session } from "./storage";
import { useCooldown } from "./useCooldown";
import { usePhotos, type Photo } from "./usePhotos";
import { uuid } from "./uuid";

const POLL_MS = 3000;
const BUSY_RETRY_MS = 2000;
const BUSY_RETRIES = 5;
/** After this long in one step, say that it is still going. */
const SLOW_MS = 10_000;
/** Statuses whose result arrives later. */
const WAITING: ReadonlySet<Status> = new Set([
  "investigating",
  "awaiting_review",
  "processing_refund",
]);
/** Marks entries built from a send response when history could not be read. */
const LOCAL = "local-";

function merge(current: Message[], incoming: Message[]): Message[] {
  if (incoming.length === 0) return current;
  const next = current.filter((m) => !m.message_id.startsWith(LOCAL));
  const seen = new Set(next.map((m) => m.message_id));
  for (const message of incoming) {
    if (!seen.has(message.message_id)) next.push(message);
  }
  return next;
}

function lastServerId(messages: Message[]): string | null {
  return messages.findLast((m) => !m.message_id.startsWith(LOCAL))?.message_id ?? null;
}

function uploadProblem(failure: ApiError, name: string): string {
  if (failure.status === 413) return `Not sent. ${name} is too large. Remove it to continue.`;
  if (failure.status === 415) {
    return `Not sent. ${name} is not a supported photo type. Remove it to continue.`;
  }
  return `Not sent. ${name} could not be uploaded. ${failure.message} Press Send to try again.`;
}

/** What is kept of the photos across a reload. */
const stored = (photos: Photo[]) =>
  photos.map(({ key, name, attachmentId }) => ({ key, name, attachmentId }));

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export interface Sending {
  text: string;
  photos: Photo[];
  uploading: boolean;
}

export function useConversation(session: Session, onSessionLost: (notice: string) => void) {
  const { token, conversationId } = session;
  const [savedDraft] = useState(() => {
    const draft = loadDraft();
    return draft?.conversationId === conversationId ? draft : null;
  });

  const [messages, setMessages] = useState<Message[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [text, setText] = useState(savedDraft?.text ?? "");
  const attached = usePhotos(savedDraft?.photos?.filter((p) => p.attachmentId !== null) ?? []);
  const [sending, setSending] = useState<Sending | null>(null);
  const [slow, setSlow] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [cooldown, startCooldown] = useCooldown();

  const draft = useRef(savedDraft);
  const messagesRef = useRef(messages);
  messagesRef.current = messages;
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const step = sending && (sending.uploading ? "uploading" : "waiting");
  useEffect(() => {
    setSlow(false);
    if (!step) return;
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(timer);
  }, [step]);

  /** True when the error ended the session. */
  const sessionEnded = useCallback(
    (failure: ApiError) => {
      if (failure.status === 401) onSessionLost("Your session expired. Log in again.");
      else if (failure.status === 404) onSessionLost("That conversation is no longer available.");
      else return false;
      return true;
    },
    [onSessionLost],
  );

  const status = messages.findLast((m) => m.status !== null)?.status ?? null;
  const caseId = messages.findLast((m) => m.case !== null)?.case?.case_id ?? null;
  const polling = status !== null && WAITING.has(status);

  // Loads the history, then polls while a result is outstanding.
  useEffect(() => {
    if (loaded && !polling) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;

    async function fetchNew() {
      let delay = POLL_MS;
      try {
        const incoming = await listMessages(token, conversationId, lastServerId(messagesRef.current));
        if (stopped) return;
        setMessages((current) => merge(current, incoming));
        setLoaded(true);
        setConnectionError(null);
      } catch (cause) {
        if (stopped || !(cause instanceof ApiError)) return;
        if (sessionEnded(cause)) return;
        if (cause.retryAfter !== null) delay = Math.max(POLL_MS, cause.retryAfter * 1000);
        setConnectionError("Could not get updates. Retrying.");
      }
      timer = setTimeout(fetchNew, delay);
    }

    timer = setTimeout(fetchNew, loaded ? POLL_MS : 0);
    return () => {
      stopped = true;
      clearTimeout(timer);
      setConnectionError(null);
    };
  }, [token, conversationId, loaded, polling, sessionEnded]);

  function addPhotos(files: File[]) {
    setError(attached.add(files));
  }

  function removePhoto(key: string) {
    // A different set of photos is a different message.
    draft.current = null;
    saveDraft(null);
    attached.remove(key);
    setError(null);
  }

  async function send() {
    const body = text.trim();
    if (!body && attached.photos.length === 0) return;
    if (sending !== null || cooldown > 0 || !loaded) return;

    // The photos move from the composer to the pending bubble.
    const photos = attached.take();
    // A retry of the same text and photos keeps its id, so it cannot be processed twice.
    const previous = draft.current;
    const same =
      previous?.text === body &&
      previous.photos?.map((p) => p.key).join() === photos.map((p) => p.key).join();
    const clientMessageId = same ? previous.clientMessageId : uuid();
    const keep = () => {
      draft.current = { conversationId, clientMessageId, text: body, photos: stored(photos) };
      saveDraft(draft.current);
    };
    keep();
    const after = lastServerId(messagesRef.current);
    const toUpload = photos.some((p) => p.attachmentId === null);
    setSending({ text: body, photos, uploading: toUpload });
    setText("");
    setError(null);
    let uploading: string | null = null;

    const attachmentIds: string[] = [];

    try {
      for (const photo of photos) {
        if (photo.attachmentId === null) {
          uploading = photo.name;
          // Only photos with a file lack an id.
          const { attachment_id } = await uploadPhoto(token, photo.file!);
          if (!alive.current) return;
          photo.attachmentId = attachment_id;
          keep();
          uploading = null;
        }
        attachmentIds.push(photo.attachmentId);
      }
      if (toUpload) setSending({ text: body, photos, uploading: false });

      let response;
      for (let attempt = 0; ; attempt++) {
        try {
          response = await sendMessage(token, conversationId, clientMessageId, body, attachmentIds);
          break;
        } catch (cause) {
          const busy = cause instanceof ApiError && cause.status === 409;
          if (!busy || attempt >= BUSY_RETRIES) throw cause;
          await sleep(BUSY_RETRY_MS);
          if (!alive.current) return;
        }
      }

      const incoming = await listMessages(token, conversationId, after).catch(() => []);
      if (!alive.current) return;
      draft.current = null;
      saveDraft(null);
      attached.discard();
      const { reply, status, citations } = response;
      const createdAt = new Date().toISOString();
      const local: Message[] = [
        {
          message_id: `${LOCAL}${clientMessageId}`,
          role: "customer",
          text: body,
          status: null,
          case: null,
          citations: [],
          notice: null,
          attachment_ids: attachmentIds,
          created_at: createdAt,
        },
        {
          message_id: `${LOCAL}${response.message_id}`,
          role: "assistant",
          text: reply,
          status,
          case: response.case,
          citations,
          notice: response.notice,
          attachment_ids: [],
          created_at: createdAt,
        },
      ];
      // A retried message may be in the history already; message_id is the reply's id.
      setMessages((current) => {
        const known = current.some((m) => m.message_id === response.message_id);
        return known || incoming.length > 0 ? merge(current, incoming) : [...current, ...local];
      });
    } catch (cause) {
      if (!alive.current) return;
      const failure = cause instanceof ApiError ? cause : new ApiError(0, "Something went wrong.");
      // A 404 from an upload says nothing about the conversation.
      if ((uploading === null || failure.status === 401) && sessionEnded(failure)) return;
      setText(body);
      attached.restore();
      if (failure.retryAfter !== null) {
        startCooldown(failure.retryAfter);
      } else if (uploading !== null) {
        setError(uploadProblem(failure, uploading));
      } else if (failure.status === 409) {
        setError("Your message is still being processed. Press Send to check again.");
      } else if (failure.message === TIMED_OUT) {
        setError(`No reply yet. ${TIMED_OUT} Press Send to try again; it won't be sent twice.`);
      } else {
        setError(`Not sent. ${failure.message} Press Send to try again.`);
      }
    } finally {
      if (alive.current) setSending(null);
    }
  }

  return {
    messages,
    loaded,
    status,
    caseId,
    text,
    setText,
    send,
    sending,
    slow,
    photos: attached.photos,
    addPhotos,
    removePhoto,
    cooldown,
    error,
    connectionError,
  };
}
