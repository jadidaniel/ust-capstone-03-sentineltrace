import { Alert, Box, Button, Typography } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { kycApplications, type KycAttribute } from '../api/kycApplications';

/** Mirrors MATCH_CONFIDENCE in app/kyc_image.py; used only when the match does not carry its own threshold. */
export const DEFAULT_IMAGE_THRESHOLD = 0.85;

const IMAGE_BOX = { maxWidth: 240, maxHeight: 240, width: '100%', objectFit: 'contain', borderRadius: 1 } as const;

/** An object URL for a Blob/File that is revoked on change and unmount. Null when the browser cannot make one. */
export function useObjectUrl(source: Blob | null): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (source === null || typeof URL.createObjectURL !== 'function') {
      setUrl(null);
      return;
    }
    let made: string | null = null;
    try {
      made = URL.createObjectURL(source);
    } catch {
      made = null;
    }
    setUrl(made);
    return () => {
      if (made !== null && typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(made);
    };
  }, [source]);
  return url;
}

/** Preview of the chosen photo before submit, with a remove button. */
export function PhotoPreview({ file, onRemove }: { file: File; onRemove: () => void }) {
  const url = useObjectUrl(file);
  if (url === null) return null;
  return (
    <Box sx={{ mt: 1 }}>
      <Box component="img" src={url} alt="Preview of the chosen customer photo" sx={IMAGE_BOX} />
      <Box>
        <Button size="small" onClick={onRemove}>
          Remove photo
        </Button>
      </Box>
    </Box>
  );
}

function percent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

/** Side-by-side of the customer photo and the watchlist reference for an image match. A person decides. */
export function PhotoComparison({ image, photo }: { image: KycAttribute | undefined; photo: File | null }) {
  const match = image?.status === 'match' ? image.matches[0] : undefined;
  const entityId = match?.entity_id;
  const customerUrl = useObjectUrl(photo);

  const reference = useQuery({
    queryKey: ['onboarding', 'watchlist-photo', entityId],
    queryFn: () => kycApplications.watchlistPhoto(entityId as string),
    enabled: entityId !== undefined,
    staleTime: Infinity,
    retry: false,
  });
  const referenceUrl = useObjectUrl(reference.data ?? null);

  if (match === undefined || entityId === undefined) return null;
  const confidence = typeof match.confidence === 'number' ? match.confidence : match.score;
  const threshold = typeof match.threshold === 'number' ? match.threshold : DEFAULT_IMAGE_THRESHOLD;
  const name =
    typeof match.list_name === 'string' ? match.list_name : typeof match.name === 'string' ? match.name : undefined;

  return (
    <Box component="section" aria-label="Photo comparison" sx={{ mt: 2 }}>
      <Typography variant="h3" sx={{ fontSize: '1.1rem', mb: 1 }}>
        Photo comparison
      </Typography>
      <Box sx={{ display: 'flex', gap: 3, flexWrap: 'wrap' }}>
        <Box component="figure" sx={{ m: 0 }}>
          {customerUrl !== null ? (
            <Box component="img" src={customerUrl} alt="Customer photo (uploaded)" sx={IMAGE_BOX} />
          ) : (
            <Typography color="text.secondary">Customer photo not available.</Typography>
          )}
          <Typography component="figcaption" variant="body2">
            Customer photo
          </Typography>
        </Box>
        <Box component="figure" sx={{ m: 0 }}>
          {referenceUrl !== null ? (
            <Box
              component="img"
              src={referenceUrl}
              alt={`Watchlist reference photo for ${name ?? entityId}`}
              sx={IMAGE_BOX}
            />
          ) : (
            <Typography color="text.secondary" role={reference.isError ? 'alert' : undefined}>
              {reference.isError ? 'Reference photo could not be loaded.' : 'Loading reference photo...'}
            </Typography>
          )}
          <Typography component="figcaption" variant="body2">
            Watchlist reference
          </Typography>
        </Box>
      </Box>
      <Typography sx={{ mt: 1 }}>
        Entity {entityId}
        {name !== undefined ? ` (${name})` : ''}. Similarity{' '}
        {typeof confidence === 'number' ? percent(confidence) : 'not given'}; match threshold {percent(threshold)}.
      </Typography>
      <Alert severity="warning" sx={{ mt: 1 }}>
        Possible face match. A Compliance Officer must compare the photos and decide; nothing is decided
        automatically.
      </Alert>
    </Box>
  );
}
