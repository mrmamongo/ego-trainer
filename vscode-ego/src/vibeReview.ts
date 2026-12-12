export type VibeReviewAction = 'preview' | 'approve' | 'reject';

export interface VibeReview {
    id: string;
    operation: 'list_files' | 'read_file' | 'write_file';
    path?: string;
    state: 'pending' | 'applying' | 'allowed' | 'applied' | 'rejected' | 'cancelled' | 'conflict' | 'failed';
    hasDiff: boolean;
}
