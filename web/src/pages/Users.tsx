import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { IconPlus } from "../components/icons";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  Field,
  Input,
  Mono,
  PageHeader,
  Select,
  Spinner,
  tbl,
} from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ROLE_LABEL } from "../lib/format";
import { REGIONS, ROLES, type AdminUser } from "../lib/types";

const PASSWORD_HINT = "At least 12 characters, with upper and lower case letters and a digit.";

function NewUserForm({ onDone }: { onDone: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({
    user_id: "u_",
    email: "",
    display_name: "",
    role: "sales_rep",
    region: "NA",
    password: "",
  });
  const create = useMutation({
    mutationFn: () => api<AdminUser>("/admin/users", { method: "POST", body: JSON.stringify(form) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["users"] });
      onDone();
    },
  });
  const set = (k: keyof typeof form) => (v: string) => setForm({ ...form, [k]: v });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate();
  };
  return (
    <Card className="mb-4">
      <CardHeader title="New user" description="The user can sign in immediately with this password." />
      <form onSubmit={submit} className="grid gap-3 p-4 md:grid-cols-3">
        <Field label="User ID" hint="Lowercase, starts with u_">
          <Input required value={form.user_id} onChange={(e) => set("user_id")(e.target.value)} />
        </Field>
        <Field label="Display name">
          <Input required value={form.display_name} onChange={(e) => set("display_name")(e.target.value)} />
        </Field>
        <Field label="Email">
          <Input type="email" required value={form.email} onChange={(e) => set("email")(e.target.value)} />
        </Field>
        <Field label="Role">
          <Select value={form.role} onChange={(e) => set("role")(e.target.value)}>
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {ROLE_LABEL[r]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Region" hint="Sales reps and managers need a region; others use GLOBAL.">
          <Select value={form.region} onChange={(e) => set("region")(e.target.value)}>
            {REGIONS.map((r) => (
              <option key={r}>{r}</option>
            ))}
          </Select>
        </Field>
        <Field label="Initial password" hint={PASSWORD_HINT}>
          <Input
            type="password"
            required
            autoComplete="new-password"
            value={form.password}
            onChange={(e) => set("password")(e.target.value)}
          />
        </Field>
        <div className="flex items-center gap-2 md:col-span-3">
          <Button type="submit" variant="primary" disabled={create.isPending}>
            Create user
          </Button>
          <Button onClick={onDone}>Cancel</Button>
          {create.error && <span className="text-xs text-red-700">{(create.error as Error).message}</span>}
        </div>
      </form>
    </Card>
  );
}

function UserRow({ u, self }: { u: AdminUser; self: boolean }) {
  const qc = useQueryClient();
  const [pw, setPw] = useState<string | null>(null);
  const patch = useMutation({
    mutationFn: (body: Partial<AdminUser>) =>
      api<AdminUser>(`/admin/users/${u.user_id}`, { method: "PATCH", body: JSON.stringify(body) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["users"] }),
  });
  const reset = useMutation({
    mutationFn: (password: string) =>
      api<void>(`/admin/users/${u.user_id}/password`, { method: "POST", body: JSON.stringify({ password }) }),
    onSuccess: () => setPw(null),
  });
  const error = (patch.error ?? reset.error) as Error | null;
  return (
    <tr className={tbl.tr}>
      <td className={tbl.td}>
        <div className="font-medium">{u.display_name}</div>
        <div className="text-xs text-zinc-500">{u.email}</div>
      </td>
      <td className={tbl.td}>
        <Mono>{u.user_id}</Mono>
      </td>
      <td className={tbl.td}>
        <Select
          aria-label={`role for ${u.user_id}`}
          disabled={self || patch.isPending}
          value={u.role}
          onChange={(e) => patch.mutate({ role: e.target.value })}
          className="w-44"
        >
          {ROLES.map((r) => (
            <option key={r} value={r}>
              {ROLE_LABEL[r]}
            </option>
          ))}
        </Select>
      </td>
      <td className={tbl.td}>
        <Select
          aria-label={`region for ${u.user_id}`}
          disabled={self || patch.isPending}
          value={u.region}
          onChange={(e) => patch.mutate({ region: e.target.value })}
          className="w-28"
        >
          {REGIONS.map((r) => (
            <option key={r}>{r}</option>
          ))}
        </Select>
      </td>
      <td className={tbl.td}>{u.active ? <Badge tone="green">Active</Badge> : <Badge>Disabled</Badge>}</td>
      <td className={`${tbl.td} whitespace-nowrap text-right`}>
        {self ? (
          <span className="text-xs text-zinc-400">Your account</span>
        ) : pw === null ? (
          <div className="flex justify-end gap-1.5">
            <Button size="sm" onClick={() => setPw("")}>
              Reset password
            </Button>
            <Button
              size="sm"
              variant={u.active ? "danger" : "secondary"}
              onClick={() => patch.mutate({ active: !u.active })}
            >
              {u.active ? "Disable" : "Enable"}
            </Button>
          </div>
        ) : (
          <form
            className="flex justify-end gap-1.5"
            onSubmit={(e) => {
              e.preventDefault();
              reset.mutate(pw);
            }}
          >
            <Input
              type="password"
              aria-label={`new password for ${u.user_id}`}
              placeholder="New password"
              autoComplete="new-password"
              value={pw}
              onChange={(e) => setPw(e.target.value)}
              className="w-44"
            />
            <Button size="sm" type="submit" variant="primary" disabled={reset.isPending}>
              Save
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setPw(null)}>
              Cancel
            </Button>
          </form>
        )}
        {error && <div className="mt-1 text-xs text-red-700">{error.message}</div>}
      </td>
    </tr>
  );
}

export function UsersPage() {
  const { user } = useAuth();
  const [creating, setCreating] = useState(false);
  const { data, isLoading, error } = useQuery({ queryKey: ["users"], queryFn: () => api<AdminUser[]>("/admin/users") });
  return (
    <>
      <PageHeader
        title="Users"
        description="Manage accounts, roles and regions. Changes take effect immediately: existing sessions of a changed user are revoked."
        actions={
          !creating && (
            <Button variant="primary" onClick={() => setCreating(true)}>
              <IconPlus size={14} /> New user
            </Button>
          )
        }
      />
      {creating && <NewUserForm onDone={() => setCreating(false)} />}
      <Card>
        {isLoading && <Spinner />}
        {error && (
          <div className="p-4">
            <Alert tone="error">{(error as Error).message}</Alert>
          </div>
        )}
        {data && (
          <table className={tbl.table}>
            <thead className={tbl.thead}>
              <tr>
                <th className={tbl.th}>Name</th>
                <th className={tbl.th}>User ID</th>
                <th className={tbl.th}>Role</th>
                <th className={tbl.th}>Region</th>
                <th className={tbl.th}>Status</th>
                <th className={tbl.th} />
              </tr>
            </thead>
            <tbody>
              {data.map((u) => (
                <UserRow key={u.user_id} u={u} self={u.user_id === user?.user_id} />
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <p className="mt-3 text-xs text-zinc-500">
        {PASSWORD_HINT} Administrators cannot approve business actions or view quotes.
      </p>
    </>
  );
}
