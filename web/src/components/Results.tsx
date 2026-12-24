import { fmtUsd } from "../lib/format";
import type { Finding, QuoteRow } from "../lib/types";
import { Badge, Card, CardHeader, EmptyState, Mono, tbl } from "./ui";

export function FindingsTable({ findings }: { findings: Finding[] }) {
  if (!findings.length) return null;
  return (
    <Card>
      <CardHeader
        title="Delay reasons"
        description="Grouped from notes, emails and approval comments. Every reason cites its source documents."
      />
      <table className={tbl.table}>
        <thead className={tbl.thead}>
          <tr>
            <th className={tbl.th}>Reason</th>
            <th className={tbl.th}>Quotes</th>
            <th className={tbl.th}>Sources</th>
          </tr>
        </thead>
        <tbody>
          {findings.map((f) => {
            const docs = [...new Set(f.citations.flatMap((c) => c.doc_ids))].sort();
            return (
              <tr key={f.reason} className={tbl.tr}>
                <td className={`${tbl.td} w-56`}>
                  <div className="font-medium">{f.label}</div>
                  <div className="text-xs text-zinc-500">
                    {f.quote_ids.length} quote{f.quote_ids.length === 1 ? "" : "s"}
                  </div>
                </td>
                <td className={tbl.td}>
                  <div className="flex flex-wrap gap-1">
                    {f.quote_ids.map((q) => (
                      <Badge key={q}>
                        <Mono>{q}</Mono>
                      </Badge>
                    ))}
                  </div>
                </td>
                <td className={tbl.td}>
                  {docs.length ? (
                    <div className="flex flex-wrap gap-1">
                      {docs.map((d) => (
                        <Badge key={d} tone="blue">
                          <Mono>{d}</Mono>
                        </Badge>
                      ))}
                    </div>
                  ) : (
                    <span className="text-xs text-zinc-400">No supporting document</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Card>
  );
}

export function QuotesTable({ quotes, total }: { quotes: QuoteRow[]; total: number }) {
  const showMargin = quotes.some((q) => q.margin_pct !== undefined);
  return (
    <Card>
      <CardHeader
        title="Quotes"
        description={
          total > quotes.length
            ? `Showing the ${quotes.length} longest-waiting of ${total} quotes you have access to.`
            : `${total} quote${total === 1 ? "" : "s"} you have access to.`
        }
      />
      {quotes.length === 0 ? (
        <EmptyState title="No quotes" />
      ) : (
        <div className="overflow-x-auto">
          <table className={tbl.table}>
            <thead className={tbl.thead}>
              <tr>
                <th className={tbl.th}>Quote</th>
                <th className={tbl.th}>Customer</th>
                <th className={tbl.th}>Owner</th>
                <th className={tbl.th}>Region</th>
                <th className={`${tbl.th} text-right`}>Amount</th>
                <th className={`${tbl.th} text-right`}>Days pending</th>
                <th className={`${tbl.th} text-right`}>Discount</th>
                {showMargin && <th className={`${tbl.th} text-right`}>Margin</th>}
                <th className={tbl.th}>Approver</th>
              </tr>
            </thead>
            <tbody>
              {quotes.map((q) => (
                <tr key={q.quote_id} className={tbl.tr}>
                  <td className={tbl.td}>
                    <Mono className="font-medium">{q.quote_id}</Mono>
                  </td>
                  <td className={tbl.td}>
                    <Mono>{q.customer_ref}</Mono>
                  </td>
                  <td className={tbl.td}>
                    <Mono>{q.owner_id}</Mono>
                  </td>
                  <td className={tbl.td}>{q.region}</td>
                  <td className={tbl.num}>{fmtUsd(q.amount_usd)}</td>
                  <td className={tbl.num}>{q.days_pending ?? "–"}</td>
                  <td className={tbl.num}>{q.discount_pct != null ? `${q.discount_pct}%` : "–"}</td>
                  {showMargin && (
                    <td className={tbl.num}>
                      <span className={q.margin_pct != null && q.margin_pct < 20 ? "font-medium text-red-700" : ""}>
                        {q.margin_pct != null ? `${q.margin_pct}%` : "–"}
                      </span>
                    </td>
                  )}
                  <td className={tbl.td}>
                    <Mono>{q.approver_id ?? "–"}</Mono>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
