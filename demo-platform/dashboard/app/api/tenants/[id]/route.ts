import { withSession, json, error } from "@/lib/api";
import { getTenant, queryAudit } from "@/lib/control";
import { getTenantWithLiveState } from "@/lib/tenants";
import { latestJobLogs, podsForNamespace } from "@/lib/k8s";
import { env } from "@/lib/env";
import { isCdSession } from "@/lib/session";
import type { TenantDetail } from "@/lib/types";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export const GET = withSession(async (_req, { params, session }) => {
  const id = params?.id;
  if (!id) return error(400, "missing id");
  if (isCdSession(session) && id !== session.tenant) return error(403, "not permitted for a CD session");

  const base = await getTenant(id);
  if (!base) return error(404, "not found");
  // CD only needs to know whether its tenant exists and what it is deployed
  // from; pods, audit history and runner logs stay facilitator-only.
  if (isCdSession(session)) return json({ id: base.id, status: base.status, branch: base.branch });

  const [tenant, pods, audit, logs] = await Promise.all([
    getTenantWithLiveState(base),
    podsForNamespace(base.namespace),
    queryAudit(id, 50),
    // Stream the latest deploy/teardown Job pod logs for this tenant.
    latestJobLogs(env.platformNamespace, `deploy-${id}-`).then(
      (d) => d ?? latestJobLogs(env.platformNamespace, `teardown-${id}-`),
    ),
  ]);

  const detail: TenantDetail = { ...tenant, pods, audit, logs };
  return json(detail);
}, { allowCd: true });
