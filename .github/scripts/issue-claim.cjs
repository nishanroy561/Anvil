const MAX_OPEN_CLAIMS = 2;
const STALE_DAYS = 7;
const DISCORD_URL = "https://discord.gg/H3UG2Uv9C";

const CLAIM_CMD = /^\s*\/(?:claim|assign)\b/im;
const UNCLAIM_CMD = /^\s*\/(?:unclaim|unassign)\b/im;
const MAINTAINER_ROLES = new Set(["OWNER", "MEMBER", "COLLABORATOR"]);

async function handleComment({ github, context, core }) {
  const { action, issue, comment } = context.payload;
  const author = comment?.user;
  if (
    (action !== "created" && action !== "edited") ||
    !issue ||
    issue.pull_request ||
    issue.state !== "open" ||
    author?.type !== "User"
  ) {
    return;
  }

  const body = comment.body ?? "";
  const isUnclaim = UNCLAIM_CMD.test(body);
  const isClaim = !isUnclaim && CLAIM_CMD.test(body);
  if (!isClaim && !isUnclaim) {
    return;
  }

  const params = { ...context.repo, issue_number: issue.number };
  const { data: current } = await github.rest.issues.get(params);
  if (current.state !== "open") {
    return;
  }

  const assignees = current.assignees ?? [];

  if (isUnclaim) {
    if (assignees.length === 0) {
      return;
    }
    const isAssigned = assignees.some((a) => a.login === author.login);
    const isMaintainer = MAINTAINER_ROLES.has(comment.author_association);
    if (!isAssigned && !isMaintainer) {
      return;
    }
    const toRemove = isAssigned ? [author.login] : assignees.map((a) => a.login);
    await github.rest.issues.removeAssignees({ ...params, assignees: toRemove });
    await github.rest.issues.createComment({
      ...params,
      body: `Released assignment (${toRemove.map((u) => `@${u}`).join(", ")}). This issue is open for \`/claim\` again.`,
    });
    return;
  }

  if (assignees.some((a) => a.login === author.login)) {
    return;
  }

  if (assignees.length > 0) {
    const holders = assignees.map((a) => `@${a.login}`).join(", ");
    await github.rest.issues.createComment({
      ...params,
      body: `Hi @${author.login}, this issue is already assigned to ${holders}. Please pick another open issue or wait until they \`/unclaim\` it.`,
    });
    return;
  }

  const { data: openAssigned } = await github.rest.issues.listForRepo({
    ...context.repo,
    state: "open",
    assignee: author.login,
    per_page: 20,
  });
  const activeIssues = openAssigned.filter((i) => !i.pull_request);
  if (activeIssues.length >= MAX_OPEN_CLAIMS) {
    const list = activeIssues.map((i) => `#${i.number}`).join(", ");
    await github.rest.issues.createComment({
      ...params,
      body: `Hi @${author.login}, you already have ${activeIssues.length} open assigned issues (${list}). Please finish or \`/unclaim\` one before claiming another (limit: ${MAX_OPEN_CLAIMS}).`,
    });
    return;
  }

  const { data: updated } = await github.rest.issues.addAssignees({
    ...params,
    assignees: [author.login],
  });
  if (!updated.assignees?.some((a) => a.login === author.login)) {
    core.warning(`GitHub did not add @${author.login} to issue #${issue.number} assignees.`);
    return;
  }

  const contributingUrl = `https://github.com/${context.repo.owner}/${context.repo.repo}/blob/main/CONTRIBUTING.md`;
  await github.rest.issues.createComment({
    ...params,
    body: [
      `Assigned to @${author.login}!`,
      "",
      `- Read [CONTRIBUTING.md](${contributingUrl}) before starting.`,
      `- Comment \`/unclaim\` anytime if you need to step back (idle claims with no open PR auto-release after ${STALE_DAYS} days).`,
      `- Join the [Anvil Discord](${DISCORD_URL}) for quick help, review pings, and SWoC Season 7 / ECWoC'27 updates.`,
    ].join("\n"),
  });
}

async function unassignStaleClaims({ github, context, core }) {
  const { data: openPrs } = await github.rest.pulls.list({
    ...context.repo,
    state: "open",
    per_page: 100,
  });
  const linkedIssues = new Set();
  for (const pr of openPrs) {
    const text = `${pr.title ?? ""}\n${pr.body ?? ""}`;
    for (const match of text.matchAll(/#(\d+)\b/g)) {
      linkedIssues.add(Number(match[1]));
    }
  }

  const { data: openIssues } = await github.rest.issues.listForRepo({
    ...context.repo,
    state: "open",
    per_page: 100,
  });

  const cutoffMs = Date.now() - STALE_DAYS * 24 * 60 * 60 * 1000;
  for (const issue of openIssues) {
    if (issue.pull_request || !issue.assignees?.length) {
      continue;
    }
    if (issue.assignees.some((a) => a.login === context.repo.owner)) {
      continue;
    }
    if (linkedIssues.has(issue.number)) {
      continue;
    }

    const { data: events } = await github.rest.issues.listEvents({
      ...context.repo,
      issue_number: issue.number,
      per_page: 100,
    });
    const assignEvents = events.filter((e) => e.event === "assigned" && e.created_at);
    const latestAssignMs = assignEvents.length
      ? Math.max(...assignEvents.map((e) => Date.parse(e.created_at)))
      : Date.parse(issue.updated_at);

    if (latestAssignMs > cutoffMs) {
      continue;
    }

    const holders = issue.assignees.map((a) => a.login);
    await github.rest.issues.removeAssignees({
      ...context.repo,
      issue_number: issue.number,
      assignees: holders,
    });
    await github.rest.issues.createComment({
      ...context.repo,
      issue_number: issue.number,
      body: `Unassigning ${holders.map((u) => `@${u}`).join(", ")} after ${STALE_DAYS} days with no linked open PR so other contributors can pick this up. Feel free to \`/claim\` it again when ready!`,
    });
    core.info(`Unassigned stale issue #${issue.number} (${holders.join(", ")})`);
  }
}

module.exports = {
  MAX_OPEN_CLAIMS,
  STALE_DAYS,
  handleComment,
  unassignStaleClaims,
};
