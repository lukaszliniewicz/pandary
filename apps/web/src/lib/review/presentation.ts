import type { NodeDetail, ReviewProposal } from "$lib/api/types";
import type { SplitPartSeed } from "$lib/splitEditor";

export interface ReviewGroup {
  nodeId: string;
  title: string;
  kind: string;
  representativeMediaId: string | null;
  proposals: ReviewProposal[];
}

export interface ProposalFamily {
  key: string;
  title: string;
  proposals: ReviewProposal[];
}

export interface ActiveReviewSplit {
  source: NodeDetail;
  proposal: ReviewProposal | null;
  initialParts?: SplitPartSeed[];
}

export interface CorrectionDraft {
  title: string;
  initialTitle: string;
  description: string;
  initialDescription: string;
  tags: string;
  initialTags: string;
  note: string;
}
