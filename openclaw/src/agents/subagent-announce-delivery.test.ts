import { beforeEach, describe, expect, it } from "vitest";
import {
  resolveAnnounceOrigin,
  resolveSubagentCompletionOrigin,
} from "./subagent-announce-delivery.js";
import {
  __testing as sessionBindingServiceTesting,
  registerSessionBindingAdapter,
} from "../infra/outbound/session-binding-service.js";

describe("resolveAnnounceOrigin telegram forum topics", () => {
  it("preserves stored forum topic thread ids when requester origin omits one for the same chat", () => {
    expect(
      resolveAnnounceOrigin(
        {
          lastChannel: "telegram",
          lastTo: "telegram:-1001234567890:topic:99",
          lastThreadId: 99,
        },
        {
          channel: "telegram",
          to: "telegram:-1001234567890",
        },
      ),
    ).toEqual({
      channel: "telegram",
      to: "telegram:-1001234567890",
      threadId: 99,
    });
  });

  it("preserves stored forum topic thread ids for legacy group-prefixed requester targets", () => {
    expect(
      resolveAnnounceOrigin(
        {
          lastChannel: "telegram",
          lastTo: "telegram:-1001234567890:topic:99",
          lastThreadId: 99,
        },
        {
          channel: "telegram",
          to: "group:-1001234567890",
        },
      ),
    ).toEqual({
      channel: "telegram",
      to: "group:-1001234567890",
      threadId: 99,
    });
  });

  it("still strips stale thread ids when the stored telegram route points at a different chat", () => {
    expect(
      resolveAnnounceOrigin(
        {
          lastChannel: "telegram",
          lastTo: "telegram:-1009999999999:topic:99",
          lastThreadId: 99,
        },
        {
          channel: "telegram",
          to: "telegram:-1001234567890",
        },
      ),
    ).toEqual({
      channel: "telegram",
      to: "telegram:-1001234567890",
    });
  });
});

describe("resolveSubagentCompletionOrigin", () => {
  beforeEach(() => {
    sessionBindingServiceTesting.resetSessionBindingAdaptersForTests();
  });

  it("keeps requester origin when conversation id cannot be resolved from target", async () => {
    registerSessionBindingAdapter({
      channel: "webchat",
      accountId: "default",
      listBySession: (requestedSessionKey) =>
        requestedSessionKey === "agent:main:subagent:child"
          ? [
              {
                bindingId: "runtime:webchat",
                targetSessionKey: "agent:main:subagent:child",
                targetKind: "subagent",
                conversation: {
                  channel: "webchat",
                  accountId: "default",
                  conversationId: "thread-webchat",
                },
                status: "active",
                boundAt: 1,
              },
            ]
          : [],
      resolveByConversation: () => null,
    });

    const origin = await resolveSubagentCompletionOrigin({
      childSessionKey: "agent:main:subagent:child",
      requesterSessionKey: "agent:main:direct:zalo-user",
      requesterOrigin: {
        channel: "zalo",
        accountId: "default",
        to: "zalo:d4180eb703e2eabcb3f3",
      },
      expectsCompletionMessage: true,
    });

    expect(origin).toEqual({
      channel: "zalo",
      accountId: "default",
      to: "zalo:d4180eb703e2eabcb3f3",
    });
  });
});
