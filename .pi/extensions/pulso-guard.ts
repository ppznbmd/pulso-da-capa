/**
 * Pulso da Capa guards.
 *
 * 1. Blocks irreversible operations on the raw data layer and `terraform destroy`.
 *    The raw pages cannot be collected again (AGENTS.md, ground rules).
 * 2. Warns once per change set when `infra/` or `readers/` changed without touching
 *    `docs/architecture.html`, which CLAUDE.md requires in the same commit.
 *
 * Soft rules that need judgement (cost approval, doc wording, labels not being
 * ground truth) stay out: a hook would only produce false positives.
 */

import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const BUCKET = /pulso-da-capa-data-\d{12}/;
const RAW_LAYER = /(?:^|[/"'\s=])(raw|rendered|shots|runs)(?:[/"'\s]|$)/;
const S3_DESTRUCTIVE = /\baws\s+s3(?:api)?\s+(?:rm|rb|mv|delete-object|delete-objects)\b/;
const S3_SYNC_DELETE = /\baws\s+s3\s+sync\b[^|;&]*\s--delete\b/;
const TERRAFORM_DESTROY = /\bterraform\s+(?:destroy|apply\b[^|;&]*[-\s]destroy)\b/;

/** Returns a reason when the command must be blocked, otherwise null. */
export function blockReason(command: string): string | null {
	const normalized = command.replace(/\s+/g, " ").trim();

	if (TERRAFORM_DESTROY.test(normalized)) {
		return "terraform destroy is off limits for this project (AGENTS.md, ground rules).";
	}

	const touchesData = RAW_LAYER.test(normalized) || BUCKET.test(normalized);
	if (!touchesData) return null;

	if (S3_DESTRUCTIVE.test(normalized) || S3_SYNC_DELETE.test(normalized)) {
		return (
			"The raw layer cannot be collected again: deleting or moving objects under " +
			"raw/, rendered/, shots/ or runs/ is forbidden (AGENTS.md, ground rules)."
		);
	}

	return null;
}

/** Changed paths from `git status --porcelain`, or null when not a repo. */
async function changedPaths(pi: ExtensionAPI, cwd: string): Promise<string[] | null> {
	const result = await pi.exec("git", ["status", "--porcelain"], { cwd }).catch(() => undefined);
	if (!result || result.code !== 0) return null;
	return result.stdout
		.split("\n")
		.filter(Boolean)
		.map((line) => line.slice(3).trim())
		.map((path) => (path.includes(" -> ") ? path.split(" -> ")[1]! : path));
}

export function missingArchitectureUpdate(paths: string[]): boolean {
	const architecture = paths.some((p) => p === "docs/architecture.html");
	if (architecture) return false;
	return paths.some((p) => p.startsWith("infra/") || p.startsWith("readers/"));
}

export default function (pi: ExtensionAPI) {
	// 1. Hard guard on destructive shell commands.
	pi.on("tool_call", async (event, ctx) => {
		if (event.toolName !== "bash") return undefined;
		const command = String(event.input.command ?? "");
		const reason = blockReason(command);
		if (!reason) return undefined;

		if (ctx.hasUI) {
			ctx.ui.notify("Blocked by pulso-guard", "warning");
		}
		return { block: true, reason };
	});

	// 2. Documentation reminder, at most once per distinct change set.
	let warnedFor = "";

	pi.on("agent_settled", async (_event: unknown, ctx: ExtensionContext) => {
		const paths = await changedPaths(pi, ctx.cwd);
		if (!paths) return;

		const signature = paths.slice().sort().join("\n");
		if (!missingArchitectureUpdate(paths)) {
			warnedFor = "";
			return;
		}
		if (signature === warnedFor) return;
		warnedFor = signature;

		ctx.ui?.notify(
			"infra/ or readers/ changed and docs/architecture.html did not. " +
				"CLAUDE.md asks for both in the same commit.",
			"warning",
		);
	});
}
