# Backpressure Field Guide

Chapter 1 Bounded queues
A bounded queue refuses work when it is full. Producers must wait or shed load.

Chapter 2 Retries
Retries must use exponential backoff with jitter. Unbounded retries amplify outages.

Chapter 3 Timeouts
Every remote call needs a deadline. A call without a deadline holds resources forever.
