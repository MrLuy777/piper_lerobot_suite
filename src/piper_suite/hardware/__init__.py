"""Hardware abstraction layer for AgileX Piper.

Submodules (`safety`, `can`, `camera`, `check`, `pose`) are kept independent so
importing ``piper_suite.hardware.safety`` never pulls in ``cv2`` or ``piper_sdk``.
"""
