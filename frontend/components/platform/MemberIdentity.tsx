'use client';

import { Avatar } from '@/components/ui/AppSurface';
import type { ConversationMember } from '@/lib/collaboration';

/** Display organization-owned profile fields; account IDs remain the identity used for grants. */
export function MemberIdentity({ member }: { member: ConversationMember }) {
  const name = member.name || member.username;
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
      <Avatar src={member.avatar || undefined} size={32} radius="xl" aria-hidden>
        {name.slice(0, 1)}
      </Avatar>
      <span style={{ display: 'grid', gap: 2, overflowWrap: 'anywhere' }}>
        <span>
          {name}
          {name !== member.username && (
            <span style={{ color: 'var(--nex-muted)' }}> · @{member.username}</span>
          )}
        </span>
        {member.position && <span style={{ fontSize: 12 }}>{member.position}</span>}
        {member.bio && (
          <span style={{ fontSize: 12, color: 'var(--nex-muted)', whiteSpace: 'pre-wrap' }}>
            {member.bio}
          </span>
        )}
      </span>
    </span>
  );
}
