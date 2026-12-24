import type {
  ButtonHTMLAttributes,
  InputHTMLAttributes,
  ReactNode,
  SelectHTMLAttributes,
  TextareaHTMLAttributes,
} from "react";
import { IconAlert, IconCheck, IconInfo } from "./icons";

export const cx = (...parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(" ");

type Variant = "primary" | "secondary" | "danger" | "ghost";
const VARIANTS: Record<Variant, string> = {
  primary: "bg-brand-600 text-white hover:bg-brand-700 border-transparent shadow-xs",
  secondary: "bg-white text-zinc-800 border-zinc-300 hover:bg-zinc-50 shadow-xs",
  danger: "bg-white text-red-700 border-red-200 hover:bg-red-50",
  ghost: "bg-transparent text-zinc-600 border-transparent hover:bg-zinc-100 hover:text-zinc-900",
};

export function Button({
  variant = "secondary",
  size = "md",
  className,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: "sm" | "md" }) {
  return (
    <button
      type="button"
      className={cx(
        "inline-flex items-center justify-center gap-1.5 rounded-md border font-medium transition-colors",
        "disabled:cursor-not-allowed disabled:opacity-50",
        size === "sm" ? "h-7 px-2.5 text-xs" : "h-8 px-3 text-[13px]",
        VARIANTS[variant],
        className,
      )}
      {...rest}
    />
  );
}

type Tone = "neutral" | "blue" | "green" | "amber" | "red" | "violet";
const TONES: Record<Tone, string> = {
  neutral: "bg-zinc-100 text-zinc-700 ring-zinc-200",
  blue: "bg-brand-50 text-brand-700 ring-brand-200",
  green: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  amber: "bg-amber-50 text-amber-800 ring-amber-200",
  red: "bg-red-50 text-red-700 ring-red-200",
  violet: "bg-violet-50 text-violet-700 ring-violet-200",
};

export function Badge({
  tone = "neutral",
  children,
  className,
}: {
  tone?: Tone;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1 rounded px-1.5 py-px text-[11px] font-medium ring-1 ring-inset whitespace-nowrap",
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

const STATUS_TONE: Record<string, Tone> = {
  completed: "green",
  approved: "green",
  ok: "green",
  allowed: "green",
  pending: "amber",
  awaiting_approval: "amber",
  running: "blue",
  rejected: "neutral",
  denied: "red",
  failed: "red",
  timeout: "red",
  error: "red",
};

export function StatusBadge({ status }: { status: string }) {
  const label = status.replace(/_/g, " ");
  return <Badge tone={STATUS_TONE[status] ?? "neutral"}>{label.charAt(0).toUpperCase() + label.slice(1)}</Badge>;
}

export function Card({ children, className }: { children: ReactNode; className?: string }) {
  return <section className={cx("rounded-lg border border-zinc-200 bg-white", className)}>{children}</section>;
}

export function CardHeader({
  title,
  description,
  actions,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-zinc-200 px-4 py-3">
      <div className="min-w-0">
        <h2 className="text-[13px] font-semibold text-zinc-900">{title}</h2>
        {description && <p className="mt-0.5 text-xs text-zinc-500">{description}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-lg font-semibold tracking-tight text-zinc-900">{title}</h1>
        {description && <p className="mt-0.5 text-[13px] text-zinc-500">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </header>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="min-w-0 rounded-lg border border-zinc-200 bg-white px-4 py-3">
      <div className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">{label}</div>
      <div className="mt-1 truncate text-base font-semibold tabular-nums text-zinc-900">{value}</div>
      {hint && <div className="mt-0.5 truncate text-xs text-zinc-500">{hint}</div>}
    </div>
  );
}

type AlertTone = "info" | "warning" | "error" | "success";
const ALERT: Record<AlertTone, { cls: string; icon: ReactNode }> = {
  info: { cls: "border-brand-200 bg-brand-50 text-brand-900", icon: <IconInfo className="text-brand-600" /> },
  warning: { cls: "border-amber-200 bg-amber-50 text-amber-900", icon: <IconAlert className="text-amber-600" /> },
  error: { cls: "border-red-200 bg-red-50 text-red-900", icon: <IconAlert className="text-red-600" /> },
  success: {
    cls: "border-emerald-200 bg-emerald-50 text-emerald-900",
    icon: <IconCheck className="text-emerald-600" />,
  },
};

export function Alert({
  tone = "info",
  title,
  children,
  actions,
}: {
  tone?: AlertTone;
  title?: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cx("flex gap-3 rounded-lg border px-4 py-3", ALERT[tone].cls)}
    >
      <div className="mt-0.5 shrink-0">{ALERT[tone].icon}</div>
      <div className="min-w-0 flex-1">
        {title && <div className="font-semibold">{title}</div>}
        {children && <div className={cx(title ? "mt-0.5" : null, "text-[13px]")}>{children}</div>}
      </div>
      {actions && <div className="shrink-0 self-center">{actions}</div>}
    </div>
  );
}

export function EmptyState({ title, description }: { title: string; description?: string }) {
  return (
    <div className="px-6 py-12 text-center">
      <div className="text-[13px] font-medium text-zinc-700">{title}</div>
      {description && <div className="mt-1 text-xs text-zinc-500">{description}</div>}
    </div>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 px-4 py-6 text-xs text-zinc-500" role="status">
      <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-zinc-300 border-t-brand-600" />
      {label}
    </div>
  );
}

const control =
  "w-full rounded-md border border-zinc-300 bg-white px-2.5 text-[13px] text-zinc-900 shadow-xs placeholder:text-zinc-400 focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-100 disabled:bg-zinc-50";

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-zinc-700">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-[11px] text-zinc-500">{hint}</span>}
    </label>
  );
}

export const Input = ({ className, ...rest }: InputHTMLAttributes<HTMLInputElement>) => (
  <input className={cx(control, "h-8", className)} {...rest} />
);
export const Select = ({ className, ...rest }: SelectHTMLAttributes<HTMLSelectElement>) => (
  <select className={cx(control, "h-8 pr-7", className)} {...rest} />
);
export const Textarea = ({ className, ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) => (
  <textarea className={cx(control, "py-2", className)} {...rest} />
);

export const Mono = ({ children, className }: { children: ReactNode; className?: string }) => (
  <span className={cx("font-mono text-[12px]", className)}>{children}</span>
);

/** Table building blocks so every table in the app looks the same. */
export const tbl = {
  table: "w-full border-collapse text-left text-[13px]",
  thead: "border-b border-zinc-200 bg-zinc-50/80",
  th: "px-3 py-2 text-[11px] font-medium uppercase tracking-wide text-zinc-500 whitespace-nowrap",
  tr: "border-b border-zinc-100 last:border-0",
  trHover: "border-b border-zinc-100 last:border-0 hover:bg-zinc-50 cursor-pointer",
  td: "px-3 py-2 align-top",
  num: "px-3 py-2 align-top text-right tabular-nums whitespace-nowrap",
};
