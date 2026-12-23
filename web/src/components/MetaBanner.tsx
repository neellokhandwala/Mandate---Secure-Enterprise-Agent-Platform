import { useQuery } from "@tanstack/react-query";
import { api } from "../api";

type Meta = { llm_provider: string; llm_model: string; fake_llm: boolean; notice: string | null };

export function MetaBanner() {
  const { data } = useQuery({ queryKey: ["meta"], queryFn: () => api<Meta>("/meta") });
  if (!data) return null;
  return data.fake_llm ? (
    <div role="status" className="bg-amber-100 px-4 py-2 text-center text-sm text-amber-900">
      Demo mode: {data.notice} Answers come from a scripted model ({data.llm_model}); security checks are real.
    </div>
  ) : (
    <div className="bg-slate-100 px-4 py-1 text-center text-xs text-slate-600">
      LLM: {data.llm_provider} / {data.llm_model}
    </div>
  );
}
