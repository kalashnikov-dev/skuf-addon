package com.arturgpt.skufaddon.api.machine;

/**
 * Implemented by a machine that provides a "sauna" environment to nearby receivers.
 * Conceptually mirrors GregTech's cleanroom provider, but instead of cleanliness it
 * exposes a heat state that is used to relax (lower) the tilt level of tilt machines.
 */
public interface ISaunaProvider {

    /**
     * @return whether the sauna is at operating temperature
     */
    boolean isHot();

    /** A hot controller may be waiting for resources or output space. */
    default boolean isCooling() {
        return isHot();
    }

    /**
     * Called when a bound receiver is removed from the world so the provider drops stale references.
     */
    default void removeReceiver(ISaunaReceiver receiver) {}
}
