const MAX_OPEN_CLAIMS = 2;
const STALE_DAYS = 7;
const DISCORD_URL = "https://discord.gg/H3UG2Uv9C";

const CLAIM_CMD = /^\s*\/(?:claim|assign)\b/im;
const UNCLAIM_CMD = /^\s*\/(?:unclaim|unassign)\b/im;
const MAINTAINER_ROLES = new Set(["OWNER", "MEMBER", "COLLABORATOR"]);
const DECISIVE_REVIEW_STATES = new Set(["APPROVED", "CHANGES_REQUESTED", "DISMISSED"]);
const ASSIGN_REQUEST_PATTERN =
  /\b(?:assign\s+(?:this|it|me)\b|assign\s+.*\bto\s+me\b|(?:would\s+like|want|love|happy|glad|interested)\s+(?:to\s+(?:work|do|take|pick|handle|tackle|contribute)|in\s+(?:working|taking|picking|contributing))|can\s+i\s+(?:work\s+on|take|pick|do|handle|contribute)|may\s+i\s+(?:work\s+on|take|pick|do|handle))\b/i;

function isAssignRequest(body) {
  return ASSIGN_REQUEST_PATTERN.test(body);
}

function programNotice(labels) {
  const names = new Set((labels ?? []).map((l) => (typeof l === "string" ? l : l?.name)));
  const isSwoc = names.has("SWoC27");
  const isWoc = names.has("woc-2027");
  if (isSwoc && isWoc) {
    return "- **Program:** Open to both **SWoC'27** and **ECWoC'27**. Please mention which program you're contributing under in your PR description so we apply the right label (one program label per PR; ECWoC'27 PRs merge starting Jan 16).";
  }
  if (isWoc) {
    return "- **Program:** ECWoC'27 (`woc-2027`) — PRs merge starting **January 16, 2027**. If you're contributing under SWoC, please `/unclaim` and pick an issue labeled `SWoC27` (we can't swap program labels).";
  }
  if (isSwoc) {
    return "- **Program:** SWoC Season 7 (`SWoC27`). If you're contributing under ECWoC'27, please `/unclaim` and pick an issue labeled `woc-2027`.";
  }
  return null;
}

function extractLinkedIssueNumbers(pr) {
  const text = `${pr.title ?? ""}\n${pr.body ?? ""}`;
  return Array.from(text.matchAll(/#(\d+)\b/g), (match) => Number(match[1]));
}

function isMaintainerApproved(reviews) {
  const latestByReviewer = new Map();
  for (const review of reviews) {
    const login = review.user?.login;
    if (!login || !MAINTAINER_ROLES.has(review.author_association)) {
      continue;
    }
    if (DECISIVE_REVIEW_STATES.has(review.state)) {
      latestByReviewer.set(login, review.state);
    }
  }
  const states = Array.from(latestByReviewer.values());
  return states.includes("APPROVED") && !states.includes("CHANGES_REQUESTED");
}

async function getApprovedLinkedIssues({ github, context, authorLogin, issueNumbers }) {
  const approved = new Set();
  if (issueNumbers.size === 0) {
    return approved;
  }

  const { data: openPrs } = await github.rest.pulls.list({
    ...context.repo,
    state: "open",
    per_page: 100,
  });

  for (const pr of openPrs) {
    if (pr.draft || pr.user?.login !== authorLogin) {
      continue;
    }
    const matchingIssues = extractLinkedIssueNumbers(pr).filter((n) => issueNumbers.has(n));
    if (matchingIssues.length === 0) {
      continue;
    }
    const { data: reviews } = await github.rest.pulls.listReviews({
      ...context.repo,
      pull_number: pr.number,
      per_page: 100,
    });
    if (isMaintainerApproved(reviews)) {
      for (const issueNumber of matchingIssues) {
        approved.add(issueNumber);
      }
    }
  }

  return approved;
}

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
    if (
      action !== "created" ||
      MAINTAINER_ROLES.has(comment.author_association) ||
      !isAssignRequest(body)
    ) {
      return;
    }

    const params = { ...context.repo, issue_number: issue.number };
    const { data: current } = await github.rest.issues.get(params);
    if (current.state !== "open") {
      return;
    }

    const assignees = current.assignees ?? [];
    if (assignees.some((a) => a.login === author.login)) {
      return;
    }

    const { data: comments } = await github.rest.issues.listComments({
      ...params,
      per_page: 100,
    });
    const alreadyNudged = comments.some(
      (c) =>
        c.user?.type === "Bot" &&
        c.body?.includes(`@${author.login}`) &&
        (c.body?.includes("/claim") || c.body?.includes("already assigned"))
    );
    if (alreadyNudged) {
      return;
    }

    if (assignees.length > 0) {
      const holders = assignees.map((a) => `@${a.login}`).join(", ");
      const openIssuesUrl = `https://github.com/${context.repo.owner}/${context.repo.repo}/issues?q=is%3Aissue+is%3Aopen+no%3Aassignee`;
      await github.rest.issues.createComment({
        ...params,
        body: [
          `Hi @${author.login}, this issue is already assigned to ${holders}.`,
          "",
          `- Browse [unassigned open issues](${openIssuesUrl}) and comment \`/claim\` on one you'd like to pick up!`,
          `- Join the [Anvil Discord](${DISCORD_URL}) for help and updates.`,
        ].join("\n"),
      });
      return;
    }

    const contributingUrl = `https://github.com/${context.repo.owner}/${context.repo.repo}/blob/main/CONTRIBUTING.md`;
    await github.rest.issues.createComment({
      ...params,
      body: [
        `Hi @${author.login}! You can comment \`/claim\` (or \`/assign\`) right here on this issue and our bot will auto-assign it to you.`,
        "",
        programNotice(current.labels),
        `- Please read [CONTRIBUTING.md](${contributingUrl}) before starting.`,
        `- You can hold up to ${MAX_OPEN_CLAIMS} in-progress issues at a time (maintainer-approved open PRs don't count against this limit).`,
        `- If you enjoy Anvil, please consider **starring the repository** ⭐ and joining our [Anvil Discord](${DISCORD_URL})!`,
      ]
        .filter((line) => line !== null)
        .join("\n"),
    });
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
    const approvedIssues = await getApprovedLinkedIssues({
      github,
      context,
      authorLogin: author.login,
      issueNumbers: new Set(activeIssues.map((i) => i.number)),
    });
    const inProgressIssues = activeIssues.filter((i) => !approvedIssues.has(i.number));
    if (inProgressIssues.length >= MAX_OPEN_CLAIMS) {
      const list = inProgressIssues.map((i) => `#${i.number}`).join(", ");
      await github.rest.issues.createComment({
        ...params,
        body: `Hi @${author.login}, you already have ${inProgressIssues.length} open assigned issues (${list}). Please finish or \`/unclaim\` one before claiming another (limit: ${MAX_OPEN_CLAIMS}).`,
      });
      return;
    }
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
      programNotice(current.labels),
      `- Read [CONTRIBUTING.md](${contributingUrl}) before starting.`,
      `- Comment \`/unclaim\` anytime if you need to step back (idle claims with no open PR auto-release after ${STALE_DAYS} days).`,
      `- Join the [Anvil Discord](${DISCORD_URL}) for quick help, review pings, and SWoC Season 7 / ECWoC'27 updates.`,
    ]
      .filter((line) => line !== null)
      .join("\n"),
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
    for (const issueNumber of extractLinkedIssueNumbers(pr)) {
      linkedIssues.add(issueNumber);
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
  extractLinkedIssueNumbers,
  isAssignRequest,
  isMaintainerApproved,
  programNotice,
  handleComment,
  unassignStaleClaims,
};
