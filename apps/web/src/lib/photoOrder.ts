import type { NodeDetail, ObservationMedia } from "$lib/api/types";

export function recordPhotos(detail: NodeDetail): ObservationMedia[] {
  const available = new Map<string, ObservationMedia>();
  for (const observation of detail.observations) {
    for (const media of observation.media) {
      if (media.mime_type.startsWith("image/") && !available.has(media.id))
        available.set(media.id, media);
    }
  }
  const photos: ObservationMedia[] = [];
  for (const id of detail.photo_order ?? []) {
    const media = available.get(id);
    if (media) {
      photos.push(media);
      available.delete(id);
    }
  }
  return [...photos, ...available.values()];
}
