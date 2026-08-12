import {
  useLayoutEffect,
  useRef,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";

import type { useConversation } from "../useConversation";
import { PHOTO_LIMIT, PHOTO_TYPES } from "../usePhotos";
import { PhotoIcon, SendIcon } from "./icons";
import { PhotoList } from "./PhotoList";

export function Composer({ chat }: { chat: ReturnType<typeof useConversation> }) {
  const input = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const busy = chat.sending !== null;
  const canSend =
    chat.loaded &&
    !busy &&
    chat.cooldown === 0 &&
    (chat.text.trim() !== "" || chat.photos.length > 0);

  // Grows with the text, up to the max-height in the stylesheet.
  useLayoutEffect(() => {
    function fit() {
      const box = input.current;
      if (!box) return;
      box.style.height = "auto";
      box.style.height = `${box.scrollHeight}px`;
    }
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [chat.text]);

  function submit(event: FormEvent) {
    event.preventDefault();
    // The Send button is about to be disabled, which would drop keyboard focus.
    input.current?.focus();
    void chat.send();
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void chat.send();
    }
  }

  function pick(event: ChangeEvent<HTMLInputElement>) {
    chat.addPhotos(Array.from(event.target.files ?? []));
    // So that the same file can be picked again after removing it.
    event.target.value = "";
    input.current?.focus();
  }

  function remove(key: string) {
    // The focused button is going away.
    input.current?.focus();
    chat.removePhoto(key);
  }

  return (
    <div className="composer">
      <p className="error" role="alert">
        {chat.cooldown > 0
          ? `Too many requests. You can send again in ${chat.cooldown} s.`
          : (chat.error ?? chat.connectionError)}
      </p>

      <div className="composer-card">
        <PhotoList photos={chat.photos} disabled={busy} onRemove={remove} />
        <form onSubmit={submit}>
          <input
            ref={picker}
            type="file"
            accept={PHOTO_TYPES.join(",")}
            multiple
            hidden
            onChange={pick}
          />
          <button
            type="button"
            className="icon-button"
            aria-label="Add photo"
            title="Add photo"
            disabled={busy || chat.photos.length >= PHOTO_LIMIT}
            onClick={() => picker.current?.click()}
          >
            <PhotoIcon />
          </button>
          <label htmlFor="message" className="visually-hidden">
            Message
          </label>
          <textarea
            id="message"
            ref={input}
            rows={1}
            maxLength={2000}
            placeholder="Describe the problem"
            value={chat.text}
            // readOnly, not disabled, so focus stays in the box.
            readOnly={busy}
            onChange={(event) => chat.setText(event.target.value)}
            onKeyDown={onKeyDown}
            autoFocus
          />
          <button
            type="submit"
            className="send-button"
            aria-label="Send"
            title="Send"
            disabled={!canSend}
          >
            <SendIcon />
          </button>
        </form>
      </div>
    </div>
  );
}
