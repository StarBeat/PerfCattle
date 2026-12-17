/*
 * gpu_counters.c - Adreno KGSL performance counter helper.
 *
 * Reads hardware performance counters through /dev/kgsl-3d0 using the
 * KGSL perfcounter ioctls.  It is designed for Android arm64 devices and
 * needs no root on ROMs that let the shell user access the kgsl device node.
 *
 * Commands:
 *   --info       print gpu_id / chip_id
 *   --scan       enumerate perfcounter group:selector pairs
 *   --read       read explicit g:s[,g:s...] pairs
 *   --bandwidth  output read/write data-beat bandwidth as CSV
 *   --metrics    output a JSON object with common Snapdragon Profiler metrics
 *
 * The metric formulas for Adreno 7xx/8xx follow the conventions used by
 * Mesa's freedreno perfcntr/pps code and Snapdragon Profiler descriptions.
 * Only a relatively small set of counters is
 * reserved at one time so it coexists with the kernel's own counters.
 */
#define _GNU_SOURCE

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#define KGSL_DEVICE_PATH "/dev/kgsl-3d0"
#define KGSL_PERFCOUNTER_PATH "/sys/class/kgsl/kgsl-3d0/perfcounter"
#define KGSL_GPUCLK_PATH "/sys/class/kgsl/kgsl-3d0/gpuclk"
#define KGSL_MAX_GPUCLK_PATH "/sys/class/kgsl/kgsl-3d0/max_gpuclk"
#define KGSL_DEVFREQ_MAX_FREQ_PATH "/sys/class/kgsl/kgsl-3d0/devfreq/max_freq"
#define KGSL_GPU_MODEL_PATH "/sys/class/kgsl/kgsl-3d0/gpu_model"

#define KGSL_IOC_TYPE 0x09

struct kgsl_devinfo {
	unsigned int device_id;
	unsigned int chip_id;
	unsigned int mmu_enabled;
	unsigned long gmem_gpubaseaddr;
	unsigned int gpu_id;
	unsigned long gmem_sizebytes;
};

struct kgsl_device_getproperty {
	unsigned int type;
	void *value;
	unsigned long sizebytes;
};

#define KGSL_PROP_DEVICE_INFO 0x1
#define IOCTL_KGSL_DEVICE_GETPROPERTY \
	_IOWR(KGSL_IOC_TYPE, 0x2, struct kgsl_device_getproperty)

struct kgsl_perfcounter_get {
	unsigned int groupid;
	unsigned int countable;
	unsigned int offset;
	unsigned int offset_hi;
	unsigned int __pad;
};

#define IOCTL_KGSL_PERFCOUNTER_GET \
	_IOWR(KGSL_IOC_TYPE, 0x38, struct kgsl_perfcounter_get)

struct kgsl_perfcounter_put {
	unsigned int groupid;
	unsigned int countable;
	unsigned int __pad[2];
};

#define IOCTL_KGSL_PERFCOUNTER_PUT \
	_IOW(KGSL_IOC_TYPE, 0x39, struct kgsl_perfcounter_put)

struct kgsl_perfcounter_read_group {
	unsigned int groupid;
	unsigned int countable;
	unsigned long long value;
};

struct kgsl_perfcounter_read {
	struct kgsl_perfcounter_read_group *reads;
	unsigned int count;
	unsigned int __pad[2];
};

#define IOCTL_KGSL_PERFCOUNTER_READ \
	_IOWR(KGSL_IOC_TYPE, 0x3B, struct kgsl_perfcounter_read)

/* KGSL perfcounter group numbers (include/uapi/linux/msm_kgsl.h) */
#define GRP_CP 0
#define GRP_RBBM 1
#define GRP_PC 2
#define GRP_TSE 6
#define GRP_LRZ 7
#define GRP_UCHE 8
#define GRP_TP 9
#define GRP_SP 10
#define GRP_VBIF 13
#define GRP_CMP 26
#define GRP_BV_PC 45
#define GRP_BV_TP 48
#define GRP_BV_SP 49
#define GRP_BV_TSE 51 /* 0x33 */

#define MAX_COUNTERS 64
#define MAX_GROUPS 0x37 /* KGSL_PERFCOUNTER_GROUP_MAX */
#define MAX_SELECTOR 256

struct perf_counter {
	unsigned int group;
	unsigned int selector;
	unsigned int offset;
	unsigned int offset_hi;
	bool acquired;
	uint64_t value;
};

struct gbif_set {
	struct perf_counter read[2];
	struct perf_counter write[2];
	int read_n;
	int write_n;
};

enum gpu_family {
	GPU_UNKNOWN = 0,
	GPU_A5XX = 5,
	GPU_A6XX = 6,
	GPU_A7XX = 7,
	GPU_A8XX = 8,
};

struct chip_info {
	uint32_t chip_id;
	uint8_t family;
	uint8_t sp_cores;
	uint8_t wave_slots;
};

struct gpu_info {
	unsigned int gpu_id;
	unsigned int chip_id;
	int family;
	int sp_cores;
	int wave_slots;
	unsigned int max_freq_mhz;
	bool is_vbif;
};

/*
 * chip_id -> shader core count (Mesa freedreno_devices.py, low 32 bits of
 * the KGSL chip id).  A shader core on Adreno 7xx/8xx has two uSPTPs and
 * each uSPTP has 128 ALUs.
 */
static const struct chip_info chip_table[] = {
	{ 0x07010000, GPU_A7XX, 1, 16 }, /* Adreno 710 */
	{ 0x43020000, GPU_A7XX, 2, 16 }, /* Adreno 720 */
	{ 0x43020100, GPU_A7XX, 2, 16 },
	{ 0x07030002, GPU_A7XX, 4, 16 }, /* Adreno 725 / 730v3 */
	{ 0x07030001, GPU_A7XX, 4, 16 }, /* Adreno 730 */
	{ 0x43030c00, GPU_A7XX, 3, 16 }, /* Adreno X1-45 */
	{ 0x43030e01, GPU_A7XX, 3, 16 },
	{ 0x43030b00, GPU_A7XX, 3, 16 }, /* Adreno 735 */
	{ 0x43050a01, GPU_A7XX, 6, 16 }, /* Adreno 740 */
	{ 0x43050c01, GPU_A7XX, 6, 16 }, /* Adreno X1-85 */
	{ 0x43050a00, GPU_A7XX, 6, 16 }, /* Adreno A32 */
	{ 0x43050b00, GPU_A7XX, 6, 16 },
	{ 0x43051401, GPU_A7XX, 6, 16 }, /* Adreno 750 */
	{ 0x43051701, GPU_A7XX, 6, 16 },

	{ 0x44010000, GPU_A8XX, 1, 16 }, /* Adreno 810 */
	{ 0x44010200, GPU_A8XX, 1, 16 },
	{ 0x44030000, GPU_A8XX, 4, 16 }, /* Adreno 825 */
	{ 0x44050000, GPU_A8XX, 6, 16 }, /* Adreno 830 */
	{ 0x44050001, GPU_A8XX, 6, 16 },
	{ 0x44050100, GPU_A8XX, 6, 16 },
	{ 0x44030a20, GPU_A8XX, 4, 32 }, /* Adreno 829 */
	{ 0x44050a31, GPU_A8XX, 6, 32 }, /* Adreno 840 */
	{ 0x44050a21, GPU_A8XX, 4, 32 }, /* Adreno 840, 2-slice */
	{ 0x44070031, GPU_A8XX, 6, 16 }, /* Adreno X2-85 */
	{ 0x44060030, GPU_A8XX, 6, 16 }, /* Adreno X2-85 */
	{ 0x44060020, GPU_A8XX, 4, 16 }, /* Adreno X2-45 */
	{ 0x44070041, GPU_A8XX, 8, 16 }, /* Adreno X2-90 */
};

enum counter_id {
	C_CP_ALWAYS = 0,
	C_RBBM_STATUS,
	C_PC_VS_BR,
	C_PC_VS_BV,
	C_PC_STALL_BR,
	C_PC_STALL_BV,
	C_UCHE_STALL,
	C_UCHE_TP,
	C_UCHE_VFD,
	C_UCHE_SP,
	C_UCHE_REQ_TP,
	C_TP_BUSY,
	C_TP_REQ_BR,
	C_TP_MISS_BR,
	C_TP_REQ_BV,
	C_TP_MISS_BV,
	C_TP_OUTPUT_PIXELS_BR,
	C_TP_OUTPUT_PIXELS_BV,
	C_TP_BILINEAR_BR,
	C_TP_BILINEAR_BV,
	C_TP_POINT_BR,
	C_TP_POINT_BV,
	C_SP_BUSY,
	C_SP_ALU,
	C_SP_STALL_BR,
	C_SP_STALL_BV,
	C_SP_NON_EXEC,
	C_SP_WAVE_CTX,
	C_SP_WAVE_CYC,
	C_SP_VS_FULL_BR,
	C_SP_VS_FULL_BV,
	C_SP_FS_FULL,
	C_SP_FS_HALF,
	C_SP_ICL1_REQ_BR,
	C_SP_ICL1_MISS_BR,
	C_SP_ICL1_REQ_BV,
	C_SP_ICL1_MISS_BV,
	C_SP_LOAD_CTRL,
	C_SP_ANY_FS,
	C_SP_ANY_VS_BR,
	C_SP_ANY_VS_BV,
	C_SP_ANY_CS,
	C_SP_PIXELS,
	C_CMP_READ,
	C_TSE_INPUT_PRIM,
	C_TSE_TRIVAL_REJ_PRIM,
	C_TSE_CLIPPED_PRIM,
	C_TSE_OUTPUT_VISIBLE_PRIM,
	C_BV_TSE_INPUT_PRIM,
	C_LRZ_TOTAL_PIXEL,
	C_LRZ_VISIBLE_PIXEL,
	C_LRZ_PRIM_KILLED,
	C_LRZ_VISIBLE_PRIM,
	C_PC_VERTEX_HITS_BR,
	C_PC_VERTEX_HITS_BV,
	C_COUNT
};

struct counter_spec {
	unsigned int group;
	unsigned int selector;
};

static const struct counter_spec a7xx_specs[C_COUNT] = {
	[C_CP_ALWAYS] = { GRP_CP, 0 },
	[C_RBBM_STATUS] = { GRP_RBBM, 6 },
	[C_PC_VS_BR] = { GRP_PC, 25 },
	[C_PC_VS_BV] = { GRP_BV_PC, 25 },
	[C_PC_STALL_BR] = { GRP_PC, 2 },
	[C_PC_STALL_BV] = { GRP_BV_PC, 2 },
	[C_UCHE_STALL] = { GRP_UCHE, 1 },
	[C_UCHE_TP] = { GRP_UCHE, 4 },
	[C_UCHE_VFD] = { GRP_UCHE, 5 },
	[C_UCHE_SP] = { GRP_UCHE, 8 },
	[C_UCHE_REQ_TP] = { GRP_UCHE, 9 },
	[C_TP_BUSY] = { GRP_TP, 0 },
	[C_TP_REQ_BR] = { GRP_TP, 6 },
	[C_TP_MISS_BR] = { GRP_TP, 7 },
	[C_TP_REQ_BV] = { GRP_BV_TP, 6 },
	[C_TP_MISS_BV] = { GRP_BV_TP, 7 },
	[C_TP_OUTPUT_PIXELS_BR] = { GRP_TP, 10 },
	[C_TP_OUTPUT_PIXELS_BV] = { GRP_BV_TP, 10 },
	[C_TP_BILINEAR_BR] = { GRP_TP, 26 },
	[C_TP_BILINEAR_BV] = { GRP_BV_TP, 26 },
	[C_TP_POINT_BR] = { GRP_TP, 25 },
	[C_TP_POINT_BV] = { GRP_BV_TP, 25 },
	[C_SP_BUSY] = { GRP_SP, 0 },
	[C_SP_ALU] = { GRP_SP, 1 },
	[C_SP_STALL_BR] = { GRP_SP, 4 },
	[C_SP_STALL_BV] = { GRP_BV_SP, 4 },
	[C_SP_NON_EXEC] = { GRP_SP, 7 },
	[C_SP_WAVE_CTX] = { GRP_SP, 8 },
	[C_SP_WAVE_CYC] = { GRP_SP, 9 },
	[C_SP_VS_FULL_BR] = { GRP_SP, 35 },
	[C_SP_VS_FULL_BV] = { GRP_BV_SP, 35 },
	[C_SP_FS_FULL] = { GRP_SP, 40 },
	[C_SP_FS_HALF] = { GRP_SP, 41 },
	[C_SP_ICL1_REQ_BR] = { GRP_SP, 51 },
	[C_SP_ICL1_MISS_BR] = { GRP_SP, 52 },
	[C_SP_ICL1_REQ_BV] = { GRP_BV_SP, 51 },
	[C_SP_ICL1_MISS_BV] = { GRP_BV_SP, 52 },
	[C_SP_LOAD_CTRL] = { GRP_SP, 63 },
	[C_SP_ANY_FS] = { GRP_SP, 74 },
	[C_SP_ANY_VS_BR] = { GRP_SP, 76 },
	[C_SP_ANY_VS_BV] = { GRP_BV_SP, 76 },
	[C_SP_ANY_CS] = { GRP_SP, 78 },
	[C_SP_PIXELS] = { GRP_SP, 101 },
	[C_CMP_READ] = { GRP_CMP, 7 },
	[C_TSE_INPUT_PRIM] = { GRP_TSE, 6 },
	[C_TSE_TRIVAL_REJ_PRIM] = { GRP_TSE, 8 },
	[C_TSE_CLIPPED_PRIM] = { GRP_TSE, 9 },
	[C_TSE_OUTPUT_VISIBLE_PRIM] = { GRP_TSE, 14 },
	[C_BV_TSE_INPUT_PRIM] = { GRP_BV_TSE, 7 },
	[C_LRZ_TOTAL_PIXEL] = { GRP_LRZ, 17 },
	[C_LRZ_VISIBLE_PIXEL] = { GRP_LRZ, 18 },
	[C_LRZ_PRIM_KILLED] = { GRP_LRZ, 12 },
	[C_LRZ_VISIBLE_PRIM] = { GRP_LRZ, 13 },
	[C_PC_VERTEX_HITS_BR] = { GRP_PC, 19 },
	[C_PC_VERTEX_HITS_BV] = { GRP_BV_PC, 19 },
};

static const struct counter_spec a8xx_specs[C_COUNT] = {
	[C_CP_ALWAYS] = { GRP_CP, 1 },
	[C_RBBM_STATUS] = { GRP_RBBM, 3 }, /* A8XX_PERF_RBBM_US_STATUS_MASKED */
	[C_PC_VS_BR] = { GRP_PC, 73 },
	[C_PC_VS_BV] = { GRP_BV_PC, 73 },
	[C_PC_STALL_BR] = { GRP_PC, 62 },
	[C_PC_STALL_BV] = { GRP_BV_PC, 62 },
	[C_UCHE_STALL] = { GRP_UCHE, 2 },
	[C_UCHE_TP] = { GRP_UCHE, 26 },
	[C_UCHE_VFD] = { GRP_UCHE, 27 },
	[C_UCHE_SP] = { GRP_UCHE, 25 },
	[C_UCHE_REQ_TP] = { GRP_UCHE, 12 },
	[C_TP_BUSY] = { GRP_TP, 1 },
	[C_TP_REQ_BR] = { GRP_TP, 7 },
	[C_TP_MISS_BR] = { GRP_TP, 8 },
	[C_TP_REQ_BV] = { GRP_BV_TP, 7 },
	[C_TP_MISS_BV] = { GRP_BV_TP, 8 },
	[C_TP_OUTPUT_PIXELS_BR] = { GRP_TP, 11 },
	[C_TP_OUTPUT_PIXELS_BV] = { GRP_BV_TP, 11 },
	[C_TP_BILINEAR_BR] = { GRP_TP, 27 },
	[C_TP_BILINEAR_BV] = { GRP_BV_TP, 27 },
	[C_TP_POINT_BR] = { GRP_TP, 26 },
	[C_TP_POINT_BV] = { GRP_BV_TP, 26 },
	[C_SP_BUSY] = { GRP_SP, 1 },
	[C_SP_ALU] = { GRP_SP, 2 },
	[C_SP_STALL_BR] = { GRP_SP, 4 },
	[C_SP_STALL_BV] = { GRP_BV_SP, 4 },
	[C_SP_NON_EXEC] = { GRP_SP, 7 },
	[C_SP_WAVE_CTX] = { GRP_SP, 8 },
	[C_SP_WAVE_CYC] = { GRP_SP, 9 },
	[C_SP_VS_FULL_BR] = { GRP_SP, 35 },
	[C_SP_VS_FULL_BV] = { GRP_BV_SP, 35 },
	[C_SP_FS_FULL] = { GRP_SP, 40 },
	[C_SP_FS_HALF] = { GRP_SP, 41 },
	[C_SP_ICL1_REQ_BR] = { GRP_SP, 51 },
	[C_SP_ICL1_MISS_BR] = { GRP_SP, 52 },
	[C_SP_ICL1_REQ_BV] = { GRP_BV_SP, 51 },
	[C_SP_ICL1_MISS_BV] = { GRP_BV_SP, 52 },
	[C_SP_LOAD_CTRL] = { GRP_SP, 63 },
	[C_SP_ANY_FS] = { GRP_SP, 74 },
	[C_SP_ANY_VS_BR] = { GRP_SP, 76 },
	[C_SP_ANY_VS_BV] = { GRP_BV_SP, 76 },
	[C_SP_ANY_CS] = { GRP_SP, 78 },
	[C_SP_PIXELS] = { GRP_SP, 101 },
	[C_CMP_READ] = { GRP_CMP, 8 },
	[C_TSE_INPUT_PRIM] = { GRP_TSE, 7 },
	[C_TSE_TRIVAL_REJ_PRIM] = { GRP_TSE, 9 },
	[C_TSE_CLIPPED_PRIM] = { GRP_TSE, 10 },
	[C_TSE_OUTPUT_VISIBLE_PRIM] = { GRP_TSE, 15 },
	[C_BV_TSE_INPUT_PRIM] = { GRP_BV_TSE, 7 },
	[C_LRZ_TOTAL_PIXEL] = { GRP_LRZ, 18 },
	[C_LRZ_VISIBLE_PIXEL] = { GRP_LRZ, 19 },
	[C_LRZ_PRIM_KILLED] = { GRP_LRZ, 13 },
	[C_LRZ_VISIBLE_PRIM] = { GRP_LRZ, 14 },
	[C_PC_VERTEX_HITS_BR] = { GRP_PC, 68 },
	[C_PC_VERTEX_HITS_BV] = { GRP_BV_PC, 68 },
};

static const char *program_name = "gpu_counters";

static void usage(void)
{
	fprintf(stderr,
		"usage: %s --info|--scan|--read g:s[,g:s...]|"
		"--bandwidth [--interval-ms N] [--count N]|"
		"--metrics [--interval-ms N] [--count N]\n",
		program_name);
}

static uint64_t now_ms(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		return 0;
	return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)ts.tv_nsec / 1000000ULL;
}

static double now_seconds(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		return 0.0;
	return (double)ts.tv_sec + (double)ts.tv_nsec / 1000000000.0;
}

static void sleep_ms(unsigned int ms)
{
	struct timespec req;
	req.tv_sec = ms / 1000;
	req.tv_nsec = (long)(ms % 1000) * 1000000L;
	while (nanosleep(&req, &req) != 0 && errno == EINTR)
		;
}

static int read_sysfs_u64(const char *path, uint64_t *value)
{
	FILE *fp = fopen(path, "r");
	char buf[128];
	if (!fp)
		return -1;
	if (!fgets(buf, sizeof(buf), fp)) {
		fclose(fp);
		return -1;
	}
	fclose(fp);
	errno = 0;
	char *end = NULL;
	unsigned long long v = strtoull(buf, &end, 0);
	if (errno || end == buf)
		return -1;
	*value = (uint64_t)v;
	return 0;
}

static int read_sysfs_string(const char *path, char *buf, size_t size)
{
	FILE *fp = fopen(path, "r");
	if (!fp)
		return -1;
	if (!fgets(buf, (int)size, fp)) {
		fclose(fp);
		return -1;
	}
	fclose(fp);
	char *p = buf;
	while (*p == ' ' || *p == '\t')
		p++;
	char *end = buf + strlen(buf);
	while (end > p && (end[-1] == '\n' || end[-1] == '\r' ||
			   end[-1] == ' ' || end[-1] == '\t'))
		end--;
	*end = '\0';
	if (p != buf)
		memmove(buf, p, (size_t)(end - p + 1));
	return 0;
}

static int enable_perfcounter(void)
{
	int fd = open(KGSL_PERFCOUNTER_PATH, O_WRONLY);
	if (fd < 0)
		return -1;
	ssize_t n = write(fd, "1\n", 2);
	close(fd);
	return n == 2 ? 0 : -1;
}

static int open_kgsl(void)
{
	int fd = open(KGSL_DEVICE_PATH, O_RDWR);
	if (fd < 0)
		fprintf(stderr, "open %s: %s\n", KGSL_DEVICE_PATH, strerror(errno));
	return fd;
}

static int kgsl_get_device_info(int fd, struct kgsl_devinfo *di)
{
	struct kgsl_device_getproperty prop;
	memset(&prop, 0, sizeof(prop));
	memset(di, 0, sizeof(*di));
	prop.type = KGSL_PROP_DEVICE_INFO;
	prop.value = di;
	prop.sizebytes = sizeof(*di);
	if (ioctl(fd, IOCTL_KGSL_DEVICE_GETPROPERTY, &prop) != 0) {
		fprintf(stderr, "DEVICE_GET_PROPERTY: %s\n", strerror(errno));
		return -1;
	}
	return 0;
}

static const struct chip_info *find_chip_info(uint32_t chip_id)
{
	for (size_t i = 0; i < sizeof(chip_table) / sizeof(chip_table[0]); i++) {
		if (chip_table[i].chip_id == chip_id)
			return &chip_table[i];
	}
	return NULL;
}

static int sp_cores_for_gpu_id(unsigned int gpu_id)
{
	switch (gpu_id) {
	case 710:
		return 1;
	case 720:
	case 722:
		return 2;
	case 725:
	case 730:
		return 4;
	case 735:
		return 3;
	case 740:
	case 750:
		return 6;
	case 810:
	case 812:
		return 1;
	case 825:
	case 829:
		return 4;
	case 830:
	case 840:
		return 6;
	default:
		return 0;
	}
}

static int family_from_number(unsigned int model)
{
	if (model >= 800 && model < 900)
		return GPU_A8XX;
	if (model >= 700 && model < 800)
		return GPU_A7XX;
	if (model >= 600 && model < 700)
		return GPU_A6XX;
	if (model >= 500 && model < 600)
		return GPU_A5XX;
	return GPU_UNKNOWN;
}

static unsigned int gpu_model_number(const char *model)
{
	const char *p = model;
	while (p && *p) {
		if (*p >= '0' && *p <= '9') {
			char *end = NULL;
			unsigned long v = strtoul(p, &end, 10);
			if (end - p >= 3 && v >= 500 && v < 1000)
				return (unsigned int)v;
			p = end;
		} else {
			p++;
		}
	}
	return 0;
}

static unsigned int model_max_freq_mhz(unsigned int number)
{
	/*
	 * Fallback when max_gpuclk is not readable by the shell.  These are
	 * the public boost clocks for the corresponding Adreno generations.
	 * Unknown models fall back to the always-on cycle counter instead of
	 * guessing a maximum.
	 */
	switch (number) {
	case 850:
		return 1450;
	case 840:
		return 1200;
	case 830:
		return 1100;
	case 829:
		return 1225;
	case 810:
		return 1050;
	case 750:
		return 1000;
	case 740:
		return 900;
	case 732:
		return 950;
	case 730:
		return 800;
	case 735:
		return 800;
	case 725:
		return 800;
	case 720:
		return 800;
	case 710:
		return 800;
	default:
		return 0;
	}
}

static void apply_model_string(struct gpu_info *info, const char *model)
{
	if (!model || !*model)
		return;
	if (strstr(model, "X1-45")) {
		if (!info->family)
			info->family = GPU_A7XX;
		info->sp_cores = 3;
		info->wave_slots = 16;
		return;
	}
	if (strstr(model, "X1-85")) {
		if (!info->family)
			info->family = GPU_A7XX;
		info->sp_cores = 6;
		info->wave_slots = 16;
		return;
	}
	if (strstr(model, "X2-45")) {
		if (!info->family)
			info->family = GPU_A8XX;
		info->sp_cores = 4;
		info->wave_slots = 16;
		return;
	}
	if (strstr(model, "X2-85")) {
		if (!info->family)
			info->family = GPU_A8XX;
		info->sp_cores = 6;
		info->wave_slots = 16;
		return;
	}
	if (strstr(model, "X2-90")) {
		if (!info->family)
			info->family = GPU_A8XX;
		info->sp_cores = 8;
		info->wave_slots = 16;
		return;
	}

	/* "Adreno730v3" / "Adreno (TM) 830" style names. */
	const char *p = model;
	while (*p) {
		if (*p >= '0' && *p <= '9') {
			char *end = NULL;
			unsigned long v = strtoul(p, &end, 10);
			if (end - p >= 3 && v >= 500 && v < 1000) {
				if (!info->family)
					info->family = family_from_number((unsigned int)v);
				if (!info->sp_cores)
					info->sp_cores = sp_cores_for_gpu_id((unsigned int)v);
				return;
			}
			p = end;
		} else {
			p++;
		}
	}
}

static void resolve_gpu_info(struct gpu_info *info)
{
	const struct chip_info *ci = find_chip_info((uint32_t)info->chip_id);
	if (ci) {
		info->family = ci->family;
		info->sp_cores = ci->sp_cores;
		info->wave_slots = ci->wave_slots;
	}

	if (!info->family)
		info->family = family_from_number(info->gpu_id);
	if (!info->family) {
		unsigned int hi = (info->chip_id >> 24) & 0xff;
		if (hi == 0x44)
			info->family = GPU_A8XX;
		else if (hi == 0x43 || hi == 0x07)
			info->family = GPU_A7XX;
	}
	char model[128];
	char *model_name = NULL;
	if (read_sysfs_string(KGSL_GPU_MODEL_PATH, model, sizeof(model)) == 0)
		model_name = model;
	if (!info->family) {
		if (model_name)
			apply_model_string(info, model_name);
	}
	if (model_name && !info->max_freq_mhz)
		info->max_freq_mhz = model_max_freq_mhz(gpu_model_number(model_name));
	if (!info->sp_cores)
		info->sp_cores = sp_cores_for_gpu_id(info->gpu_id);
	if (!info->wave_slots)
		info->wave_slots = 16;
	if (!info->family) {
		/* Older chips are still handled for bandwidth; keep a sane default. */
		if (info->gpu_id == 630 || (info->gpu_id >= 500 && info->gpu_id < 600))
			info->family = info->gpu_id >= 600 ? GPU_A6XX : GPU_A5XX;
	}
	/*
	 * Only a630 among the a6xx family still uses VBIF.  Other a6xx
	 * devices (and all a7xx/a8xx) use GBIF.  a5xx also uses VBIF.
	 */
	info->is_vbif = (info->family == GPU_A5XX) ||
			(info->family == GPU_A6XX && info->gpu_id == 630);
}

static int perf_get(int fd, struct perf_counter *c)
{
	struct kgsl_perfcounter_get req;
	memset(&req, 0, sizeof(req));
	req.groupid = c->group;
	req.countable = c->selector;
	if (ioctl(fd, IOCTL_KGSL_PERFCOUNTER_GET, &req) != 0)
		return -1;
	c->offset = req.offset;
	c->offset_hi = req.offset_hi;
	c->acquired = true;
	return 0;
}

static void perf_put(int fd, struct perf_counter *c)
{
	struct kgsl_perfcounter_put req;
	if (!c->acquired)
		return;
	memset(&req, 0, sizeof(req));
	req.groupid = c->group;
	req.countable = c->selector;
	(void)ioctl(fd, IOCTL_KGSL_PERFCOUNTER_PUT, &req);
	c->acquired = false;
}

static int perf_read_counters(int fd, struct perf_counter *counters, int n)
{
	struct kgsl_perfcounter_read_group groups[MAX_COUNTERS];
	int map[MAX_COUNTERS];
	int m = 0;

	for (int i = 0; i < n; i++) {
		if (!counters[i].acquired)
			continue;
		if (m >= MAX_COUNTERS)
			break;
		memset(&groups[m], 0, sizeof(groups[m]));
		groups[m].groupid = counters[i].group;
		groups[m].countable = counters[i].selector;
		map[m] = i;
		m++;
	}
	if (m == 0)
		return 0;

	struct kgsl_perfcounter_read req;
	memset(&req, 0, sizeof(req));
	req.reads = groups;
	req.count = (unsigned int)m;
	if (ioctl(fd, IOCTL_KGSL_PERFCOUNTER_READ, &req) != 0) {
		fprintf(stderr, "COUNTER_READ failed: %s\n", strerror(errno));
		return -1;
	}
	for (int i = 0; i < m; i++)
		counters[map[i]].value = (uint64_t)groups[i].value;
	return 0;
}

static void acquire_gbif_pair(int fd, const struct counter_spec *specs,
			      struct gbif_set *gbif, bool try_all,
			      const struct counter_spec *all_read,
			      const struct counter_spec *all_write,
			      const struct counter_spec *fallback, int fallback_read_n,
			      int fallback_write_n)
{
	gbif->read_n = 0;
	gbif->write_n = 0;
	memset(gbif->read, 0, sizeof(gbif->read));
	memset(gbif->write, 0, sizeof(gbif->write));

	if (try_all && all_read && all_write) {
		struct perf_counter r = { .group = all_read->group,
					  .selector = all_read->selector };
		struct perf_counter w = { .group = all_write->group,
					  .selector = all_write->selector };
		if (perf_get(fd, &r) == 0 && perf_get(fd, &w) == 0) {
			gbif->read[0] = r;
			gbif->write[0] = w;
			gbif->read_n = 1;
			gbif->write_n = 1;
			return;
		}
		perf_put(fd, &r);
		perf_put(fd, &w);
	}

	(void)specs;
	for (int i = 0; i < fallback_read_n && i < 2; i++) {
		struct perf_counter c = {
			.group = fallback[i].group,
			.selector = fallback[i].selector,
		};
		if (perf_get(fd, &c) == 0)
			gbif->read[gbif->read_n++] = c;
	}
	for (int i = 0; i < fallback_write_n && i < 2; i++) {
		struct perf_counter c = {
			.group = fallback[2 + i].group,
			.selector = fallback[2 + i].selector,
		};
		if (perf_get(fd, &c) == 0)
			gbif->write[gbif->write_n++] = c;
	}
}

static void release_gbif(int fd, struct gbif_set *gbif)
{
	for (int i = 0; i < gbif->read_n; i++)
		perf_put(fd, &gbif->read[i]);
	for (int i = 0; i < gbif->write_n; i++)
		perf_put(fd, &gbif->write[i]);
	gbif->read_n = 0;
	gbif->write_n = 0;
}

static int acquire_gbif(int fd, const struct gpu_info *info, struct gbif_set *gbif)
{
	memset(gbif, 0, sizeof(*gbif));

	if (info->family == GPU_A7XX) {
		static const struct counter_spec all_r = { GRP_VBIF, 78 };
		static const struct counter_spec all_w = { GRP_VBIF, 79 };
		static const struct counter_spec fb[4] = {
			{ GRP_VBIF, 34 }, { GRP_VBIF, 35 },
			{ GRP_VBIF, 46 }, { GRP_VBIF, 47 },
		};
		acquire_gbif_pair(fd, NULL, gbif, true, &all_r, &all_w, fb, 2, 2);
	} else if (info->family == GPU_A8XX) {
		static const struct counter_spec all_r = { GRP_VBIF, 150 };
		static const struct counter_spec all_w = { GRP_VBIF, 151 };
		static const struct counter_spec fb[4] = {
			{ GRP_VBIF, 34 }, { GRP_VBIF, 35 },
			{ GRP_VBIF, 46 }, { GRP_VBIF, 47 },
		};
		acquire_gbif_pair(fd, NULL, gbif, true, &all_r, &all_w, fb, 2, 2);
	} else if (info->is_vbif) {
		static const struct counter_spec fb[4] = {
			{ GRP_VBIF, 63 }, { GRP_VBIF, 0 },
			{ GRP_VBIF, 84 }, { GRP_VBIF, 0 },
		};
		acquire_gbif_pair(fd, NULL, gbif, false, NULL, NULL, fb, 1, 1);
	} else if (info->family == GPU_A6XX) {
		static const struct counter_spec fb[4] = {
			{ GRP_VBIF, 34 }, { GRP_VBIF, 35 },
			{ GRP_VBIF, 46 }, { GRP_VBIF, 47 },
		};
		acquire_gbif_pair(fd, NULL, gbif, false, NULL, NULL, fb, 2, 2);
	} else {
		/* Best effort for unknown chips: GBIF first, then VBIF. */
		static const struct counter_spec fb[4] = {
			{ GRP_VBIF, 34 }, { GRP_VBIF, 35 },
			{ GRP_VBIF, 46 }, { GRP_VBIF, 47 },
		};
		acquire_gbif_pair(fd, NULL, gbif, false, NULL, NULL, fb, 2, 2);
		if (gbif->read_n == 0 || gbif->write_n == 0) {
			release_gbif(fd, gbif);
			static const struct counter_spec vfb[4] = {
				{ GRP_VBIF, 63 }, { GRP_VBIF, 0 },
				{ GRP_VBIF, 84 }, { GRP_VBIF, 0 },
			};
			acquire_gbif_pair(fd, NULL, gbif, false, NULL, NULL, vfb, 1, 1);
		}
	}
	return (gbif->read_n > 0 && gbif->write_n > 0) ? 0 : -1;
}

static int gbif_read(int fd, struct gbif_set *gbif)
{
	if (perf_read_counters(fd, gbif->read, gbif->read_n) != 0)
		return -1;
	if (perf_read_counters(fd, gbif->write, gbif->write_n) != 0)
		return -1;
	return 0;
}

static uint64_t gbif_sum_read(const struct gbif_set *gbif)
{
	uint64_t sum = 0;
	for (int i = 0; i < gbif->read_n; i++)
		sum += gbif->read[i].value;
	return sum;
}

static uint64_t gbif_sum_write(const struct gbif_set *gbif)
{
	uint64_t sum = 0;
	for (int i = 0; i < gbif->write_n; i++)
		sum += gbif->write[i].value;
	return sum;
}

static const struct counter_spec *specs_for_family(int family)
{
	if (family == GPU_A7XX)
		return a7xx_specs;
	if (family == GPU_A8XX)
		return a8xx_specs;
	return NULL;
}

static int acquire_metrics_counters(int fd, int family, struct perf_counter *counters)
{
	const struct counter_spec *specs = specs_for_family(family);
	memset(counters, 0, sizeof(struct perf_counter) * C_COUNT);
	if (!specs)
		return 0;
	for (int i = 0; i < C_COUNT; i++) {
		counters[i].group = specs[i].group;
		counters[i].selector = specs[i].selector;
		(void)perf_get(fd, &counters[i]);
	}
	return 0;
}

static void release_metrics_counters(int fd, struct perf_counter *counters)
{
	for (int i = 0; i < C_COUNT; i++)
		perf_put(fd, &counters[i]);
}

static uint64_t delta64(uint64_t cur, uint64_t prev)
{
	/* A reset (e.g. power collapse) must not turn into a huge spike. */
	if (cur < prev)
		return 0;
	return cur - prev;
}

static bool have(const struct perf_counter *c)
{
	return c->acquired;
}

static bool ratio(double num, double den, double *out)
{
	if (!(den > 0.0))
		return false;
	*out = num / den;
	return true;
}

static bool percent(double num, double den, double *out)
{
	if (!(den > 0.0))
		return false;
	double v = 100.0 * num / den;
	if (v < 0.0)
		v = 0.0;
	if (v > 100.0)
		v = 100.0;
	*out = v;
	return true;
}

struct metrics_result {
	bool has_gpu_bw_read, has_gpu_bw_write;
	double gpu_bw_read, gpu_bw_write;
	bool has_freq; double freq_mhz;
	bool has_max_freq; double max_freq_mhz;
	bool has_util; double util_pct;
	bool has_bus_busy; double bus_busy_pct;
	bool has_sp_mem; double sp_mem_mbps;
	bool has_tex_mem; double tex_mem_mbps;
	bool has_vertex_mem; double vertex_mem_mbps;
	bool has_avg_frag; double avg_bytes_frag;
	bool has_avg_vertex; double avg_bytes_vertex;
	bool has_shaders_stalled; double shaders_stalled_pct;
	bool has_linear_filtered; double linear_filtered_pct;
	bool has_nearest_filtered; double nearest_filtered_pct;
	bool has_time_shading_fragments; double time_shading_fragments_pct;
	bool has_time_shading_vertices; double time_shading_vertices_pct;
	bool has_stalled_sysmem; double stalled_sysmem_pct;
	bool has_time_compute; double time_compute_pct;
	bool has_alu_capacity; double alu_capacity_pct;
	bool has_wave_occupancy; double wave_occupancy_pct;
	bool has_kernel_load; double kernel_load_pct;
	bool has_image_l2; double image_l2_hit_pct;
	bool has_l1_hit; double l1_hit_pct;
	bool has_load_store; double load_store_pct;
	bool has_time_alu; double time_alu_pct;
	bool has_shaders_busy; double shaders_busy_pct;
	bool has_tex_pipes_busy; double tex_pipes_busy_pct;
	bool has_tex_fetch_stall; double tex_fetch_stall_pct;
	bool has_vertex_fetch_stall; double vertex_fetch_stall_pct;
	bool has_texture_l2_miss; double texture_l2_miss_pct;
	bool has_texture_l1_miss; double texture_l1_miss_pct;
	bool has_icache_miss; double icache_miss_pct;
	bool has_pre_clipped; double pre_clipped_per_sec;
	bool has_prims_triv; double prims_triv_pct;
	bool has_prims_clipped; double prims_clipped_pct;
	bool has_avg_vertices; double avg_vertices_per_polygon;
	bool has_avg_polygon_area; double avg_polygon_area;
	bool has_reused_vertices; double reused_vertices_per_sec;
	bool has_visible_prim_bins; double visible_prim_bins_per_sec;
	bool has_submitted_prims; double submitted_prims_per_sec;
	bool has_bv_prims; double bv_prims_per_sec;
	bool has_render_pass_prims; double render_pass_prims_per_sec;
	bool has_rasterized_prims; double rasterized_prims_per_sec;
	bool has_lrz_prims_killed; double lrz_prims_killed_per_sec;
	bool has_lrz_pixel_killed_pct; double lrz_pixel_killed_pct;
};

static void compute_metrics(const struct gpu_info *info,
			    const struct perf_counter *c,
			    const uint64_t *prev,
			    bool have_gbif,
			    uint64_t gbif_read_cur, uint64_t gbif_read_prev,
			    uint64_t gbif_write_cur, uint64_t gbif_write_prev,
			    double elapsed,
			    uint64_t max_gpuclk,
			    struct metrics_result *m)
{
	memset(m, 0, sizeof(*m));
	if (elapsed <= 0.0)
		return;

	uint64_t d[C_COUNT];
	for (int i = 0; i < C_COUNT; i++)
		d[i] = have(&c[i]) ? delta64(c[i].value, prev[i]) : 0;

	uint64_t gbif_r = delta64(gbif_read_cur, gbif_read_prev);
	uint64_t gbif_w = delta64(gbif_write_cur, gbif_write_prev);

	/* GBIF/VBIF traffic. */
	if (have_gbif) {
		m->gpu_bw_read = (double)gbif_r * 32.0 / elapsed / 1000000.0;
		m->has_gpu_bw_read = true;
		m->gpu_bw_write = (double)gbif_w * 32.0 / elapsed / 1000000.0;
		m->has_gpu_bw_write = true;
	}

	if (have(&c[C_CP_ALWAYS])) {
		m->freq_mhz = (double)d[C_CP_ALWAYS] / elapsed / 1000000.0;
		m->has_freq = true;
	} else {
		uint64_t clk = 0;
		if (read_sysfs_u64(KGSL_GPUCLK_PATH, &clk) == 0) {
			m->freq_mhz = (double)clk / 1000000.0;
			m->has_freq = true;
		}
	}
	if (max_gpuclk > 0) {
		m->max_freq_mhz = (double)max_gpuclk / 1000000.0;
		m->has_max_freq = true;
	}

	/*
	 * Snapdragon Profiler's GPU % Utilization is
	 * RBBM_STATUS_MASKED / (max_gpuclk * time). Some Android builds make
	 * max_gpuclk unreadable to the shell. In that case use the always-on
	 * GPU cycle counter as the denominator so the metric still reflects
	 * the busy fraction at the current clock instead of disappearing.
	 */
	if (have(&c[C_RBBM_STATUS])) {
		double denominator = 0.0;
		if (max_gpuclk > 0) {
			denominator = (double)max_gpuclk * elapsed;
		} else if (have(&c[C_CP_ALWAYS])) {
			denominator = (double)d[C_CP_ALWAYS];
		}
		if (denominator > 0.0 &&
		    percent((double)d[C_RBBM_STATUS], denominator, &m->util_pct))
			m->has_util = true;
	}

	if (have(&c[C_RBBM_STATUS]) && have(&c[C_UCHE_STALL]) && have_gbif) {
		double num = (double)d[C_UCHE_STALL] + (double)gbif_r + (double)gbif_w;
		if (percent(num, 4.0 * (double)d[C_RBBM_STATUS], &m->bus_busy_pct))
			m->has_bus_busy = true;
	}

	if (have(&c[C_UCHE_SP])) {
		m->sp_mem_mbps = (double)d[C_UCHE_SP] * 32.0 / elapsed / 1000000.0;
		m->has_sp_mem = true;
	}

	if (have(&c[C_UCHE_TP]) && have(&c[C_CMP_READ])) {
		double num = (double)d[C_UCHE_TP] + (double)d[C_CMP_READ];
		m->tex_mem_mbps = num * 32.0 / elapsed / 1000000.0;
		m->has_tex_mem = true;
	}

	if (have(&c[C_UCHE_VFD])) {
		m->vertex_mem_mbps = (double)d[C_UCHE_VFD] * 32.0 / elapsed / 1000000.0;
		m->has_vertex_mem = true;
	}

	if (have(&c[C_UCHE_TP]) && have(&c[C_SP_PIXELS])) {
		if (ratio((double)d[C_UCHE_TP] * 32.0, (double)d[C_SP_PIXELS],
			  &m->avg_bytes_frag))
			m->has_avg_frag = true;
	}

	if (have(&c[C_UCHE_VFD]) && have(&c[C_PC_VS_BR]) && have(&c[C_PC_VS_BV])) {
		uint64_t vs = d[C_PC_VS_BR] + d[C_PC_VS_BV];
		if (ratio((double)d[C_UCHE_VFD] * 32.0, (double)vs,
			  &m->avg_bytes_vertex))
			m->has_avg_vertex = true;
	}

	if (have(&c[C_UCHE_STALL]) && have(&c[C_RBBM_STATUS])) {
		if (percent((double)d[C_UCHE_STALL],
			    4.0 * (double)d[C_RBBM_STATUS],
			    &m->stalled_sysmem_pct))
			m->has_stalled_sysmem = true;
	}

	if (info->sp_cores > 0) {
		double usptp = (double)info->sp_cores * 2.0;
		if (have(&c[C_SP_NON_EXEC]) && have(&c[C_RBBM_STATUS])) {
			if (percent((double)d[C_SP_NON_EXEC],
				    usptp * (double)d[C_RBBM_STATUS],
				    &m->shaders_stalled_pct))
				m->has_shaders_stalled = true;
		}
		if (have(&c[C_SP_BUSY]) && have(&c[C_RBBM_STATUS])) {
			double num = (double)d[C_SP_BUSY];
			if (num == 0.0 && have(&c[C_TP_BUSY]))
				num = (double)d[C_TP_BUSY];
			if (percent(num, usptp * (double)d[C_RBBM_STATUS],
				    &m->shaders_busy_pct))
				m->has_shaders_busy = true;
		}
		if (have(&c[C_TP_BUSY]) && have(&c[C_RBBM_STATUS])) {
			if (percent((double)d[C_TP_BUSY],
				    usptp * (double)d[C_RBBM_STATUS],
				    &m->tex_pipes_busy_pct))
				m->has_tex_pipes_busy = true;
		}
		if (have(&c[C_SP_STALL_BR]) && have(&c[C_SP_STALL_BV]) &&
		    have(&c[C_RBBM_STATUS])) {
			double num = (double)d[C_SP_STALL_BR] + (double)d[C_SP_STALL_BV];
			if (percent(num, usptp * (double)d[C_RBBM_STATUS],
				    &m->tex_fetch_stall_pct))
				m->has_tex_fetch_stall = true;
		}
		if (have(&c[C_RBBM_STATUS]) && have(&c[C_SP_BUSY]) &&
		    have(&c[C_CP_ALWAYS])) {
			double num = (double)d[C_RBBM_STATUS] -
				     (double)d[C_SP_BUSY] * usptp;
			if (percent(num, (double)d[C_CP_ALWAYS], &m->kernel_load_pct))
				m->has_kernel_load = true;
		}
	}

	if (have(&c[C_SP_ANY_FS]) && have(&c[C_SP_ANY_VS_BR]) &&
	    have(&c[C_SP_ANY_VS_BV]) && have(&c[C_SP_ANY_CS])) {
		double total = (double)d[C_SP_ANY_FS] + (double)d[C_SP_ANY_VS_BR] +
			       (double)d[C_SP_ANY_VS_BV];
		if (percent((double)d[C_SP_ANY_CS], total, &m->time_compute_pct))
			m->has_time_compute = true;
		if (percent((double)d[C_SP_ANY_FS] - (double)d[C_SP_ANY_CS],
			    total, &m->time_shading_fragments_pct))
			m->has_time_shading_fragments = true;
		if (percent((double)d[C_SP_ANY_VS_BR] + (double)d[C_SP_ANY_VS_BV],
			    total, &m->time_shading_vertices_pct))
			m->has_time_shading_vertices = true;
	}

	if (have(&c[C_SP_VS_FULL_BR]) && have(&c[C_SP_VS_FULL_BV]) &&
	    have(&c[C_SP_FS_FULL]) && have(&c[C_SP_FS_HALF]) &&
	    have(&c[C_SP_BUSY])) {
		double num = (double)d[C_SP_VS_FULL_BR] +
			     (double)d[C_SP_VS_FULL_BV] +
			     (double)d[C_SP_FS_FULL] +
			     (double)d[C_SP_FS_HALF] / 2.0;
		double den = (double)d[C_SP_BUSY] * 128.0;
		if (percent(num, den, &m->alu_capacity_pct))
			m->has_alu_capacity = true;
	}

	if (have(&c[C_SP_WAVE_CTX]) && have(&c[C_SP_WAVE_CYC])) {
		double den = (double)d[C_SP_WAVE_CYC] * (double)info->wave_slots;
		if (percent((double)d[C_SP_WAVE_CTX], den, &m->wave_occupancy_pct))
			m->has_wave_occupancy = true;
	}

	if (have(&c[C_UCHE_REQ_TP]) && have(&c[C_UCHE_TP])) {
		double req = (double)d[C_UCHE_REQ_TP];
		double num = req - (double)d[C_UCHE_TP] / 2.0;
		if (percent(num, req, &m->image_l2_hit_pct))
			m->has_image_l2 = true;
		if (percent(2.0 * (double)d[C_UCHE_TP], req, &m->texture_l2_miss_pct))
			m->has_texture_l2_miss = true;
	}

	if (have(&c[C_TP_REQ_BR]) && have(&c[C_TP_MISS_BR])) {
		double num = (double)d[C_TP_REQ_BR] - (double)d[C_TP_MISS_BR];
		if (percent(num, (double)d[C_TP_REQ_BR], &m->l1_hit_pct))
			m->has_l1_hit = true;
	}
	if (have(&c[C_TP_REQ_BR]) && have(&c[C_TP_MISS_BR]) &&
	    have(&c[C_TP_REQ_BV]) && have(&c[C_TP_MISS_BV])) {
		double req = (double)d[C_TP_REQ_BR] + (double)d[C_TP_REQ_BV];
		double miss = (double)d[C_TP_MISS_BR] + (double)d[C_TP_MISS_BV];
		if (percent(miss, req, &m->texture_l1_miss_pct))
			m->has_texture_l1_miss = true;
	}
	if (have(&c[C_TP_OUTPUT_PIXELS_BR]) && have(&c[C_TP_OUTPUT_PIXELS_BV]) &&
	    have(&c[C_TP_BILINEAR_BR]) && have(&c[C_TP_BILINEAR_BV])) {
		double pixels = (double)d[C_TP_OUTPUT_PIXELS_BR] +
				(double)d[C_TP_OUTPUT_PIXELS_BV];
		double bilinear = (double)d[C_TP_BILINEAR_BR] +
				  (double)d[C_TP_BILINEAR_BV];
		if (percent(bilinear, pixels, &m->linear_filtered_pct))
			m->has_linear_filtered = true;
	}
	if (have(&c[C_TP_OUTPUT_PIXELS_BR]) && have(&c[C_TP_OUTPUT_PIXELS_BV]) &&
	    have(&c[C_TP_POINT_BR]) && have(&c[C_TP_POINT_BV])) {
		double pixels = (double)d[C_TP_OUTPUT_PIXELS_BR] +
				(double)d[C_TP_OUTPUT_PIXELS_BV];
		double point = (double)d[C_TP_POINT_BR] + (double)d[C_TP_POINT_BV];
		if (percent(point, pixels, &m->nearest_filtered_pct))
			m->has_nearest_filtered = true;
	}

	if (have(&c[C_SP_LOAD_CTRL]) && have(&c[C_SP_BUSY])) {
		if (percent((double)d[C_SP_LOAD_CTRL], (double)d[C_SP_BUSY],
			    &m->load_store_pct))
			m->has_load_store = true;
	}

	if (have(&c[C_SP_ALU]) && have(&c[C_SP_BUSY])) {
		if (percent((double)d[C_SP_ALU] / 2.0, (double)d[C_SP_BUSY],
			    &m->time_alu_pct))
			m->has_time_alu = true;
	}

	if (have(&c[C_PC_STALL_BR]) && have(&c[C_PC_STALL_BV]) &&
	    have(&c[C_RBBM_STATUS])) {
		double num = (double)d[C_PC_STALL_BR] + (double)d[C_PC_STALL_BV];
		if (percent(num, (double)d[C_RBBM_STATUS],
			    &m->vertex_fetch_stall_pct))
			m->has_vertex_fetch_stall = true;
	}

	if (have(&c[C_SP_ICL1_REQ_BR]) && have(&c[C_SP_ICL1_MISS_BR]) &&
	    have(&c[C_SP_ICL1_REQ_BV]) && have(&c[C_SP_ICL1_MISS_BV])) {
		double req = (double)d[C_SP_ICL1_REQ_BR] + (double)d[C_SP_ICL1_REQ_BV];
		double miss = (double)d[C_SP_ICL1_MISS_BR] + (double)d[C_SP_ICL1_MISS_BV];
		if (percent(miss, req, &m->icache_miss_pct))
			m->has_icache_miss = true;
	}

	if (have(&c[C_TSE_INPUT_PRIM])) {
		m->pre_clipped_per_sec = (double)d[C_TSE_INPUT_PRIM] / elapsed;
		m->has_pre_clipped = true;
		if (have(&c[C_TSE_TRIVAL_REJ_PRIM])) {
			if (percent((double)d[C_TSE_TRIVAL_REJ_PRIM],
				    (double)d[C_TSE_INPUT_PRIM], &m->prims_triv_pct))
				m->has_prims_triv = true;
		}
		if (have(&c[C_TSE_CLIPPED_PRIM])) {
			if (percent((double)d[C_TSE_CLIPPED_PRIM],
				    (double)d[C_TSE_INPUT_PRIM], &m->prims_clipped_pct))
				m->has_prims_clipped = true;
		}
	}
	if (have(&c[C_TSE_OUTPUT_VISIBLE_PRIM])) {
		m->visible_prim_bins_per_sec = (double)d[C_TSE_OUTPUT_VISIBLE_PRIM] / elapsed;
		m->has_visible_prim_bins = true;
	}
	/*
	 * Geometry funnel: TSE input prims are what the app submitted
	 * (Snapdragon Profiler's "Submitted" primitive count).  Adreno is a
	 * binning GPU: the BV (binning) pipe sees every primitive once, and the
	 * BR (rendering) pipe re-processes primitives per covered bin, so the
	 * BV counter would be the closest match to the API-level submission
	 * count.  However some a8xx devices report bogus/near-zero BV_TSE
	 * deltas even under load, so the BV value is only trusted when it is
	 * sane; otherwise fall back to the BR counter.  Prims that survive
	 * LRZ rejection reach the rasterizer.
	 */
	{
		double br = 0.0;
		bool have_br = have(&c[C_TSE_INPUT_PRIM]);
		if (have_br)
			br = (double)d[C_TSE_INPUT_PRIM];
		double bv = 0.0;
		bool bv_sane = false;
		if (have(&c[C_BV_TSE_INPUT_PRIM])) {
			bv = (double)d[C_BV_TSE_INPUT_PRIM];
			m->bv_prims_per_sec = bv / elapsed;
			m->has_bv_prims = true;
			/*
			 * Binning processes at least every primitive the
			 * rendering pass sees (multi-bin primitives repeat),
			 * so a sane BV rate is >= BR.  Tiny or inverted BV
			 * deltas mean the device does not implement this
			 * counter usefully.
			 */
			bv_sane = bv > br && br > 0.0;
		}
		if (have_br) {
			m->submitted_prims_per_sec =
				(bv_sane ? bv : br) / elapsed;
			m->has_submitted_prims = true;
		}
		if (have(&c[C_TSE_INPUT_PRIM])) {
			m->render_pass_prims_per_sec =
				(double)d[C_TSE_INPUT_PRIM] / elapsed;
			m->has_render_pass_prims = true;
		}
	}
	if (have(&c[C_LRZ_VISIBLE_PRIM])) {
		m->rasterized_prims_per_sec = (double)d[C_LRZ_VISIBLE_PRIM] / elapsed;
		m->has_rasterized_prims = true;
	} else if (have(&c[C_TSE_OUTPUT_VISIBLE_PRIM])) {
		m->rasterized_prims_per_sec =
			(double)d[C_TSE_OUTPUT_VISIBLE_PRIM] / elapsed;
		m->has_rasterized_prims = true;
	}
	if (have(&c[C_LRZ_PRIM_KILLED])) {
		m->lrz_prims_killed_per_sec =
			(double)d[C_LRZ_PRIM_KILLED] / elapsed;
		m->has_lrz_prims_killed = true;
	}
	if (have(&c[C_LRZ_TOTAL_PIXEL]) && have(&c[C_LRZ_VISIBLE_PIXEL])) {
		double killed = (double)d[C_LRZ_TOTAL_PIXEL] -
				(double)d[C_LRZ_VISIBLE_PIXEL];
		if (percent(killed, (double)d[C_LRZ_TOTAL_PIXEL],
			    &m->lrz_pixel_killed_pct))
			m->has_lrz_pixel_killed_pct = true;
	}
	if (have(&c[C_PC_VS_BR]) && have(&c[C_PC_VS_BV]) &&
	    have(&c[C_TSE_INPUT_PRIM])) {
		double vs = (double)d[C_PC_VS_BR] + (double)d[C_PC_VS_BV];
		if (ratio(vs, (double)d[C_TSE_INPUT_PRIM], &m->avg_vertices_per_polygon))
			m->has_avg_vertices = true;
	}
	if (have(&c[C_SP_PIXELS]) && have(&c[C_TSE_OUTPUT_VISIBLE_PRIM])) {
		if (ratio((double)d[C_SP_PIXELS],
			  (double)d[C_TSE_OUTPUT_VISIBLE_PRIM], &m->avg_polygon_area))
			m->has_avg_polygon_area = true;
	}
	if (have(&c[C_PC_VERTEX_HITS_BR]) && have(&c[C_PC_VERTEX_HITS_BV])) {
		double hits = (double)d[C_PC_VERTEX_HITS_BR] + (double)d[C_PC_VERTEX_HITS_BV];
		m->reused_vertices_per_sec = hits / elapsed;
		m->has_reused_vertices = true;
	}
}

static void json_add_double(bool *first, const char *key, double value)
{
	printf("%s\"%s\":%.6f", *first ? "" : ",", key, value);
	*first = false;
}

static void print_metrics_json(const struct metrics_result *m)
{
	bool first = true;
	printf("{");
	if (m->has_gpu_bw_read)
		json_add_double(&first, "gpu_bw_read", m->gpu_bw_read);
	if (m->has_gpu_bw_write)
		json_add_double(&first, "gpu_bw_write", m->gpu_bw_write);
	if (m->has_freq)
		json_add_double(&first, "gpu_freq_mhz", m->freq_mhz);
	if (m->has_max_freq)
		json_add_double(&first, "gpu_max_freq_mhz", m->max_freq_mhz);
	if (m->has_util)
		json_add_double(&first, "gpu_util_pct", m->util_pct);
	if (m->has_bus_busy)
		json_add_double(&first, "gpu_bus_busy_pct", m->bus_busy_pct);
	if (m->has_sp_mem)
		json_add_double(&first, "sp_mem_read_mbps", m->sp_mem_mbps);
	if (m->has_tex_mem)
		json_add_double(&first, "texture_mem_read_mbps", m->tex_mem_mbps);
	if (m->has_vertex_mem)
		json_add_double(&first, "vertex_mem_read_mbps", m->vertex_mem_mbps);
	if (m->has_avg_frag)
		json_add_double(&first, "avg_bytes_per_fragment", m->avg_bytes_frag);
	if (m->has_avg_vertex)
		json_add_double(&first, "avg_bytes_per_vertex", m->avg_bytes_vertex);
	if (m->has_shaders_stalled)
		json_add_double(&first, "shaders_stalled_pct", m->shaders_stalled_pct);
	if (m->has_linear_filtered)
		json_add_double(&first, "linear_filtered_pct", m->linear_filtered_pct);
	if (m->has_nearest_filtered)
		json_add_double(&first, "nearest_filtered_pct", m->nearest_filtered_pct);
	if (m->has_stalled_sysmem)
		json_add_double(&first, "stalled_on_system_memory_pct",
				m->stalled_sysmem_pct);
	if (m->has_time_compute)
		json_add_double(&first, "time_compute_pct", m->time_compute_pct);
	if (m->has_time_shading_fragments)
		json_add_double(&first, "time_shading_fragments_pct",
				m->time_shading_fragments_pct);
	if (m->has_time_shading_vertices)
		json_add_double(&first, "time_shading_vertices_pct",
				m->time_shading_vertices_pct);
	if (m->has_alu_capacity)
		json_add_double(&first, "shader_alu_capacity_pct",
				m->alu_capacity_pct);
	if (m->has_wave_occupancy)
		json_add_double(&first, "wave_context_occupancy_pct",
				m->wave_occupancy_pct);
	if (m->has_kernel_load)
		json_add_double(&first, "kernel_load_cycles_pct", m->kernel_load_pct);
	if (m->has_image_l2)
		json_add_double(&first, "image_read_l2_hit_pct", m->image_l2_hit_pct);
	if (m->has_l1_hit)
		json_add_double(&first, "l1_hit_pct", m->l1_hit_pct);
	if (m->has_load_store)
		json_add_double(&first, "load_store_utilization_pct", m->load_store_pct);
	if (m->has_time_alu)
		json_add_double(&first, "time_alus_working_pct", m->time_alu_pct);
	if (m->has_shaders_busy)
		json_add_double(&first, "shaders_busy_pct", m->shaders_busy_pct);
	if (m->has_tex_pipes_busy)
		json_add_double(&first, "texture_pipes_busy_pct", m->tex_pipes_busy_pct);
	if (m->has_tex_fetch_stall)
		json_add_double(&first, "texture_fetch_stall_pct",
				m->tex_fetch_stall_pct);
	if (m->has_vertex_fetch_stall)
		json_add_double(&first, "vertex_fetch_stall_pct",
				m->vertex_fetch_stall_pct);
	if (m->has_texture_l2_miss)
		json_add_double(&first, "texture_l2_miss_pct", m->texture_l2_miss_pct);
	if (m->has_texture_l1_miss)
		json_add_double(&first, "texture_l1_miss_pct", m->texture_l1_miss_pct);
	if (m->has_icache_miss)
		json_add_double(&first, "instruction_cache_miss_pct", m->icache_miss_pct);
	if (m->has_pre_clipped)
		json_add_double(&first, "pre_clipped_polygons_per_sec",
				m->pre_clipped_per_sec);
	if (m->has_prims_triv)
		json_add_double(&first, "prims_trivially_rejected_pct",
				m->prims_triv_pct);
	if (m->has_prims_clipped)
		json_add_double(&first, "prims_clipped_pct", m->prims_clipped_pct);
	if (m->has_avg_vertices)
		json_add_double(&first, "average_vertices_per_polygon",
				m->avg_vertices_per_polygon);
	if (m->has_avg_polygon_area)
		json_add_double(&first, "average_polygon_area",
				m->avg_polygon_area);
	if (m->has_reused_vertices)
		json_add_double(&first, "reused_vertices_per_sec",
				m->reused_vertices_per_sec);
	if (m->has_visible_prim_bins)
		json_add_double(&first, "visible_primitive_bins_per_sec",
				m->visible_prim_bins_per_sec);
	if (m->has_submitted_prims)
		json_add_double(&first, "submitted_prims_per_sec",
				m->submitted_prims_per_sec);
	if (m->has_bv_prims)
		json_add_double(&first, "bv_prims_per_sec", m->bv_prims_per_sec);
	if (m->has_render_pass_prims)
		json_add_double(&first, "render_pass_prims_per_sec",
				m->render_pass_prims_per_sec);
	if (m->has_rasterized_prims)
		json_add_double(&first, "rasterized_prims_per_sec",
				m->rasterized_prims_per_sec);
	if (m->has_lrz_prims_killed)
		json_add_double(&first, "lrz_prims_killed_per_sec",
				m->lrz_prims_killed_per_sec);
	if (m->has_lrz_pixel_killed_pct)
		json_add_double(&first, "lrz_pixel_killed_pct",
				m->lrz_pixel_killed_pct);
	printf("}\n");
}

static int cmd_info(void)
{
	int fd = open_kgsl();
	if (fd < 0)
		return 1;
	struct kgsl_devinfo di;
	int ret = 0;
	if (kgsl_get_device_info(fd, &di) != 0) {
		ret = 1;
	} else {
		printf("gpu_id=%u chip_id=%u\n", di.gpu_id, di.chip_id);
	}
	close(fd);
	return ret;
}

static int parse_counter_list(const char *arg, struct perf_counter *out, int max)
{
	char *copy = strdup(arg);
	if (!copy)
		return -1;
	int n = 0;
	char *save = NULL;
	for (char *tok = strtok_r(copy, ",", &save); tok;
	     tok = strtok_r(NULL, ",", &save)) {
		unsigned int g = 0, s = 0;
		if (sscanf(tok, " %u:%u", &g, &s) != 2) {
			fprintf(stderr, "bad counter list: %s\n", arg);
			free(copy);
			return -1;
		}
		if (n >= max) {
			fprintf(stderr, "too many counters (max %d)\n", max);
			free(copy);
			return -1;
		}
		memset(&out[n], 0, sizeof(out[n]));
		out[n].group = g;
		out[n].selector = s;
		n++;
	}
	free(copy);
	return n;
}

static int cmd_read(const char *list, unsigned int interval_ms, unsigned int count)
{
	struct perf_counter counters[MAX_COUNTERS];
	int n = parse_counter_list(list, counters, MAX_COUNTERS);
	if (n <= 0)
		return 1;

	int fd = open_kgsl();
	if (fd < 0)
		return 1;
	(void)enable_perfcounter();

	int ret = 0;
	int acquired = 0;
	for (int i = 0; i < n; i++) {
		if (perf_get(fd, &counters[i]) != 0) {
			fprintf(stderr, "COUNTER_GET %u:%u failed: %s\n",
				counters[i].group, counters[i].selector,
				strerror(errno));
			ret = 1;
			break;
		}
		acquired++;
	}
	if (acquired == 0) {
		close(fd);
		return 1;
	}

	printf("t_ms");
	for (int i = 0; i < acquired; i++)
		printf(",g%u_s%u", counters[i].group, counters[i].selector);
	printf("\n");

	for (unsigned int c = 0; c < count; c++) {
		if (perf_read_counters(fd, counters, acquired) != 0) {
			ret = 1;
			break;
		}
		printf("%" PRId64, (int64_t)now_ms());
		for (int i = 0; i < acquired; i++)
			printf(",%" PRIu64, counters[i].value);
		printf("\n");
		if (c + 1 < count)
			sleep_ms(interval_ms);
	}

	for (int i = 0; i < acquired; i++)
		perf_put(fd, &counters[i]);
	close(fd);
	return ret;
}

static int cmd_scan(void)
{
	int fd = open_kgsl();
	if (fd < 0)
		return 1;
	(void)enable_perfcounter();

	int found = 0;
	for (unsigned int g = 0; g < MAX_GROUPS; g++) {
		for (unsigned int s = 0; s < MAX_SELECTOR; s++) {
			struct perf_counter c;
			memset(&c, 0, sizeof(c));
			c.group = g;
			c.selector = s;
			if (perf_get(fd, &c) == 0) {
				printf("%u:%u\n", g, s);
				perf_put(fd, &c);
				found++;
			}
		}
	}
	printf("scan found %d counters\n", found);
	close(fd);
	return found > 0 ? 0 : 1;
}

static int cmd_bandwidth(unsigned int interval_ms, unsigned int count)
{
	int fd = open_kgsl();
	if (fd < 0)
		return 1;
	(void)enable_perfcounter();

	struct gpu_info info;
	memset(&info, 0, sizeof(info));
	struct kgsl_devinfo di;
	if (kgsl_get_device_info(fd, &di) != 0) {
		close(fd);
		return 1;
	}
	info.gpu_id = di.gpu_id;
	info.chip_id = di.chip_id;
	resolve_gpu_info(&info);

	struct gbif_set gbif;
	if (acquire_gbif(fd, &info, &gbif) != 0) {
		fprintf(stderr, "VBIF read/write counters unavailable\n");
		release_gbif(fd, &gbif);
		close(fd);
		return 1;
	}

	uint64_t prev_r = 0, prev_w = 0;
	if (gbif_read(fd, &gbif) != 0) {
		release_gbif(fd, &gbif);
		close(fd);
		return 1;
	}
	prev_r = gbif_sum_read(&gbif);
	prev_w = gbif_sum_write(&gbif);

	printf("t_ms,read_MBps,write_MBps\n");
	double last_t = now_seconds();
	for (unsigned int i = 0; i < count; i++) {
		sleep_ms(interval_ms);
		if (gbif_read(fd, &gbif) != 0)
			break;
		uint64_t cur_r = gbif_sum_read(&gbif);
		uint64_t cur_w = gbif_sum_write(&gbif);
		double now = now_seconds();
		double elapsed = now - last_t;
		if (elapsed <= 0.0)
			elapsed = (double)interval_ms / 1000.0;
		uint64_t dr = delta64(cur_r, prev_r);
		uint64_t dw = delta64(cur_w, prev_w);
		double r = (double)dr * 32.0 / elapsed / 1000000.0;
		double w = (double)dw * 32.0 / elapsed / 1000000.0;
		printf("%" PRId64 ",%.3f,%.3f\n", (int64_t)now_ms(), r, w);
		prev_r = cur_r;
		prev_w = cur_w;
		last_t = now;
	}

	release_gbif(fd, &gbif);
	close(fd);
	return 0;
}

static int cmd_metrics(unsigned int interval_ms, unsigned int count)
{
	int fd = open_kgsl();
	if (fd < 0)
		return 1;
	(void)enable_perfcounter();

	struct gpu_info info;
	memset(&info, 0, sizeof(info));
	struct kgsl_devinfo di;
	if (kgsl_get_device_info(fd, &di) != 0) {
		close(fd);
		return 1;
	}
	info.gpu_id = di.gpu_id;
	info.chip_id = di.chip_id;
	resolve_gpu_info(&info);

	struct gbif_set gbif;
	bool have_gbif = acquire_gbif(fd, &info, &gbif) == 0;
	if (!have_gbif)
		release_gbif(fd, &gbif);

	struct perf_counter counters[C_COUNT];
	acquire_metrics_counters(fd, info.family, counters);

	uint64_t max_gpuclk = 0;
	if (read_sysfs_u64(KGSL_MAX_GPUCLK_PATH, &max_gpuclk) != 0) {
		if (read_sysfs_u64(KGSL_DEVFREQ_MAX_FREQ_PATH, &max_gpuclk) != 0)
			max_gpuclk = 0;
	}
	if (!max_gpuclk && info.max_freq_mhz)
		max_gpuclk = (uint64_t)info.max_freq_mhz * 1000000ULL;

	uint64_t prev[C_COUNT];
	memset(prev, 0, sizeof(prev));
	uint64_t prev_gbif_r = 0, prev_gbif_w = 0;

	if (have_gbif) {
		if (gbif_read(fd, &gbif) != 0) {
			have_gbif = false;
			release_gbif(fd, &gbif);
		} else {
			prev_gbif_r = gbif_sum_read(&gbif);
			prev_gbif_w = gbif_sum_write(&gbif);
		}
	}
	if (perf_read_counters(fd, counters, C_COUNT) != 0) {
		release_gbif(fd, &gbif);
		release_metrics_counters(fd, counters);
		close(fd);
		return 1;
	}
	for (int i = 0; i < C_COUNT; i++)
		prev[i] = counters[i].value;

	double last_t = now_seconds();
	for (unsigned int i = 0; i < count; i++) {
		sleep_ms(interval_ms);
		if (have_gbif && gbif_read(fd, &gbif) != 0) {
			have_gbif = false;
			release_gbif(fd, &gbif);
		}
		if (perf_read_counters(fd, counters, C_COUNT) != 0)
			break;
		double now = now_seconds();
		double elapsed = now - last_t;
		uint64_t cur_gbif_r = have_gbif ? gbif_sum_read(&gbif) : 0;
		uint64_t cur_gbif_w = have_gbif ? gbif_sum_write(&gbif) : 0;

		struct metrics_result m;
		compute_metrics(&info, counters, prev, have_gbif,
				cur_gbif_r, prev_gbif_r,
				cur_gbif_w, prev_gbif_w, elapsed, max_gpuclk, &m);
		print_metrics_json(&m);

		for (int j = 0; j < C_COUNT; j++)
			prev[j] = counters[j].value;
		prev_gbif_r = cur_gbif_r;
		prev_gbif_w = cur_gbif_w;
		last_t = now;
	}

	release_gbif(fd, &gbif);
	release_metrics_counters(fd, counters);
	close(fd);
	return 0;
}

int main(int argc, char **argv)
{
	if (argc < 2) {
		usage();
		return 1;
	}
	program_name = argv[0];

	if (strcmp(argv[1], "--info") == 0)
		return cmd_info();
	if (strcmp(argv[1], "--scan") == 0)
		return cmd_scan();

	if (strcmp(argv[1], "--read") == 0 || strcmp(argv[1], "--bandwidth") == 0 ||
	    strcmp(argv[1], "--metrics") == 0) {
		unsigned int interval_ms = 1000;
		unsigned int count = strcmp(argv[1], "--metrics") == 0 ? 1 : 5;
		const char *list = NULL;
		int i = 2;
		if (strcmp(argv[1], "--read") == 0) {
			if (i >= argc) {
				usage();
				return 1;
			}
			list = argv[i++];
		}
		for (; i < argc; i++) {
			if (strcmp(argv[i], "--interval-ms") == 0 && i + 1 < argc) {
				interval_ms = (unsigned int)strtoul(argv[++i], NULL, 10);
				if (interval_ms == 0)
					interval_ms = 1;
			} else if (strcmp(argv[i], "--count") == 0 && i + 1 < argc) {
				count = (unsigned int)strtoul(argv[++i], NULL, 10);
			} else {
				fprintf(stderr, "unknown argument: %s\n", argv[i]);
				usage();
				return 1;
			}
		}
		if (strcmp(argv[1], "--read") == 0)
			return cmd_read(list, interval_ms, count);
		if (strcmp(argv[1], "--bandwidth") == 0)
			return cmd_bandwidth(interval_ms, count);
		return cmd_metrics(interval_ms, count);
	}

	usage();
	return 1;
}
