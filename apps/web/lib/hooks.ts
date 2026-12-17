"use client";

import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import type { Me } from "@/lib/schemas";

export function useMe() {
  return useQuery<Me>({
    queryKey: ["me"],
    queryFn: api.getMe,
    retry: false,
    staleTime: 30_000,
  });
}
