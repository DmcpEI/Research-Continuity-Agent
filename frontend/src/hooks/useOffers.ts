import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { getOffers } from '../api/client';
import { useSources } from './useSources';

/** The open questions that something added since may answer. Asking the server is what makes it look. */
export function useOffers() {
  const { dataUpdatedAt } = useSources();
  const { data } = useQuery({
    queryKey: ['offers', dataUpdatedAt], // the library may be another one: asked again
    queryFn: getOffers,
    enabled: dataUpdatedAt > 0,
    gcTime: 10_000,
    placeholderData: keepPreviousData,
    refetchInterval: ({ state }) => (state.data?.is_looking ? 2000 : state.data?.is_waiting ? 30_000 : false),
  });
  return data?.offers ?? [];
}
