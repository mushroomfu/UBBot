/* SPDX-License-Identifier: GPL-2.0+ WITH Linux-syscall-note */
#ifndef _UAPI_UB_UBUS_H
#define _UAPI_UB_UBUS_H
struct ub_device_info {
    unsigned int dev_id;
    unsigned int numa_node;
    unsigned int flags;
};
#endif
