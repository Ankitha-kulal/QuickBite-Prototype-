import type { Photo } from "../usePhotos";
import { CloseIcon } from "./icons";

interface Props {
  photos: Photo[];
  disabled: boolean;
  onRemove: (key: string) => void;
}

export function PhotoList({ photos, disabled, onRemove }: Props) {
  if (photos.length === 0) return null;
  return (
    <ul className="photos" aria-label="Photos to send">
      {photos.map((photo) => (
        <li key={photo.key}>
          {photo.url ? (
            <img src={photo.url} alt={photo.name} />
          ) : (
            <span className="no-preview">Uploaded</span>
          )}
          <span className="name">{photo.name}</span>
          <button
            type="button"
            aria-label={`Remove photo ${photo.name}`}
            title="Remove photo"
            disabled={disabled}
            onClick={() => onRemove(photo.key)}
          >
            <CloseIcon />
          </button>
        </li>
      ))}
    </ul>
  );
}
