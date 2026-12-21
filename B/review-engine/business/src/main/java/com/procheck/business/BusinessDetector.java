package com.procheck.business;

import com.procheck.engine.Review;

/** Providers register a versioned detector and return evidence tied to the supplied revisions. */
public interface BusinessDetector extends Review.Detector {
    // A risk requiring human verification carries an insufficientEvidenceReason on the hit.
    // Missing evidence or unavailable capabilities belong in NOT_COVERED coverage.
}
