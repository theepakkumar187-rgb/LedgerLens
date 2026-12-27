/*
 * Dev-only shared memory shim for running Postgres inside restrictive macOS sandboxes
 * (for example an AI agent sandbox) where System V shared memory segments can be created
 * but never reopened or removed, and POSIX shm_unlink is denied.
 *
 * Postgres uses a tiny System V segment only as a data-directory interlock; the main
 * shared memory uses anonymous mmap and dynamic shared memory is set to "mmap" by
 * scripts/local_services.sh. This shim emulates shmget/shmat/shmdt/shmctl in-process with
 * anonymous shared mappings (inherited by forked backends), emulates System V semaphores
 * with process-shared mutex/condvar pairs, and makes shm_open fail so initdb does not pick
 * POSIX dynamic shared memory. The postmaster.pid lock file still prevents two servers on
 * one data directory.
 *
 * Loaded only through DYLD_INSERT_LIBRARIES by the wrapper that local_services.sh installs
 * when it detects the sandbox. Never used in CI, Docker or production.
 */
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <stddef.h>
#include <string.h>
#include <sys/ipc.h>
#include <sys/mman.h>
#include <sys/sem.h>
#include <sys/shm.h>

#define MAX_SEGMENTS 64
#define FIRST_ID 7000000

struct segment {
  int used;
  int id;
  key_t key;
  size_t size;
  void *addr;
};

static struct segment segments[MAX_SEGMENTS];
static int next_id = FIRST_ID;

static struct segment *find_by_id(int id) {
  for (int i = 0; i < MAX_SEGMENTS; i++) {
    if (segments[i].used && segments[i].id == id) return &segments[i];
  }
  return NULL;
}

static int shim_shmget(key_t key, size_t size, int flags) {
  if (key != IPC_PRIVATE) {
    for (int i = 0; i < MAX_SEGMENTS; i++) {
      if (segments[i].used && segments[i].key == key) {
        if ((flags & IPC_CREAT) && (flags & IPC_EXCL)) {
          errno = EEXIST;
          return -1;
        }
        return segments[i].id;
      }
    }
  }
  if (!(flags & IPC_CREAT)) {
    errno = ENOENT;
    return -1;
  }
  for (int i = 0; i < MAX_SEGMENTS; i++) {
    if (!segments[i].used) {
      void *addr = mmap(NULL, size ? size : 1, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANON, -1, 0);
      if (addr == MAP_FAILED) return -1;
      segments[i].used = 1;
      segments[i].id = next_id++;
      segments[i].key = key;
      segments[i].size = size ? size : 1;
      segments[i].addr = addr;
      return segments[i].id;
    }
  }
  errno = ENOSPC;
  return -1;
}

static void *shim_shmat(int id, const void *addr, int flags) {
  (void)addr;
  (void)flags;
  struct segment *seg = find_by_id(id);
  if (seg == NULL) {
    errno = EINVAL;
    return (void *)-1;
  }
  return seg->addr;
}

static int shim_shmdt(const void *addr) {
  (void)addr;
  return 0;
}

static int shim_shmctl(int id, int cmd, struct shmid_ds *buf) {
  struct segment *seg = find_by_id(id);
  if (seg == NULL) {
    errno = EINVAL;
    return -1;
  }
  if (cmd == IPC_RMID) {
    munmap(seg->addr, seg->size);
    memset(seg, 0, sizeof(*seg));
    return 0;
  }
  if (cmd == IPC_STAT && buf != NULL) {
    memset(buf, 0, sizeof(*buf));
    buf->shm_segsz = seg->size;
    buf->shm_nattch = 1;
    return 0;
  }
  return 0;
}

/* ------------------------------------------------------------------ semaphores
 * Postgres on macOS uses System V semaphores for LWLock waits. All sets are created by the
 * postmaster before it forks backends, so process-shared mutex/condvar pairs placed in
 * anonymous shared mappings are visible to every backend. */

struct sem_cell {
  pthread_mutex_t mutex;
  pthread_cond_t cond;
  int value;
};

struct sem_set {
  int used;
  int id;
  key_t key;
  int nsems;
  struct sem_cell *cells;
};

static struct sem_set sem_sets[MAX_SEGMENTS * 4];
static int next_sem_id = FIRST_ID;
#define MAX_SEM_SETS ((int)(sizeof(sem_sets) / sizeof(sem_sets[0])))

static struct sem_set *find_sem(int id) {
  for (int i = 0; i < MAX_SEM_SETS; i++) {
    if (sem_sets[i].used && sem_sets[i].id == id) return &sem_sets[i];
  }
  return NULL;
}

static int shim_semget(key_t key, int nsems, int flags) {
  if (key != IPC_PRIVATE) {
    for (int i = 0; i < MAX_SEM_SETS; i++) {
      if (sem_sets[i].used && sem_sets[i].key == key) {
        if ((flags & IPC_CREAT) && (flags & IPC_EXCL)) {
          errno = EEXIST;
          return -1;
        }
        return sem_sets[i].id;
      }
    }
  }
  if (!(flags & IPC_CREAT)) {
    errno = ENOENT;
    return -1;
  }
  if (nsems <= 0) {
    errno = EINVAL;
    return -1;
  }
  for (int i = 0; i < MAX_SEM_SETS; i++) {
    if (sem_sets[i].used) continue;
    size_t bytes = sizeof(struct sem_cell) * (size_t)nsems;
    struct sem_cell *cells =
        mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANON, -1, 0);
    if (cells == MAP_FAILED) return -1;
    pthread_mutexattr_t ma;
    pthread_condattr_t ca;
    pthread_mutexattr_init(&ma);
    pthread_mutexattr_setpshared(&ma, PTHREAD_PROCESS_SHARED);
    pthread_condattr_init(&ca);
    pthread_condattr_setpshared(&ca, PTHREAD_PROCESS_SHARED);
    for (int s = 0; s < nsems; s++) {
      pthread_mutex_init(&cells[s].mutex, &ma);
      pthread_cond_init(&cells[s].cond, &ca);
      cells[s].value = 0;
    }
    pthread_mutexattr_destroy(&ma);
    pthread_condattr_destroy(&ca);
    sem_sets[i].used = 1;
    sem_sets[i].id = next_sem_id++;
    sem_sets[i].key = key;
    sem_sets[i].nsems = nsems;
    sem_sets[i].cells = cells;
    return sem_sets[i].id;
  }
  errno = ENOSPC;
  return -1;
}

static int shim_semctl(int id, int num, int cmd, ...) {
  struct sem_set *set = find_sem(id);
  if (set == NULL) {
    errno = EINVAL;
    return -1;
  }
  if (cmd == IPC_RMID) {
    munmap(set->cells, sizeof(struct sem_cell) * (size_t)set->nsems);
    memset(set, 0, sizeof(*set));
    return 0;
  }
  if (cmd == IPC_STAT) {
    return 0;
  }
  if (num < 0 || num >= set->nsems) {
    errno = EINVAL;
    return -1;
  }
  struct sem_cell *cell = &set->cells[num];
  switch (cmd) {
    case SETVAL: {
      va_list ap;
      va_start(ap, cmd);
      union semun arg = va_arg(ap, union semun);
      va_end(ap);
      pthread_mutex_lock(&cell->mutex);
      cell->value = arg.val;
      pthread_cond_broadcast(&cell->cond);
      pthread_mutex_unlock(&cell->mutex);
      return 0;
    }
    case GETVAL: {
      pthread_mutex_lock(&cell->mutex);
      int value = cell->value;
      pthread_mutex_unlock(&cell->mutex);
      return value;
    }
    case GETPID:
      return 0;
    default:
      return 0;
  }
}

static int shim_semop(int id, struct sembuf *ops, size_t nops) {
  struct sem_set *set = find_sem(id);
  if (set == NULL) {
    errno = EINVAL;
    return -1;
  }
  for (size_t i = 0; i < nops; i++) {
    int num = ops[i].sem_num;
    if (num < 0 || num >= set->nsems) {
      errno = EFBIG;
      return -1;
    }
    struct sem_cell *cell = &set->cells[num];
    int op = ops[i].sem_op;
    pthread_mutex_lock(&cell->mutex);
    if (op > 0) {
      cell->value += op;
      pthread_cond_broadcast(&cell->cond);
    } else if (op < 0) {
      while (cell->value < -op) {
        if (ops[i].sem_flg & IPC_NOWAIT) {
          pthread_mutex_unlock(&cell->mutex);
          errno = EAGAIN;
          return -1;
        }
        pthread_cond_wait(&cell->cond, &cell->mutex);
      }
      cell->value += op;
    } else {
      while (cell->value != 0) {
        if (ops[i].sem_flg & IPC_NOWAIT) {
          pthread_mutex_unlock(&cell->mutex);
          errno = EAGAIN;
          return -1;
        }
        pthread_cond_wait(&cell->cond, &cell->mutex);
      }
    }
    pthread_mutex_unlock(&cell->mutex);
  }
  return 0;
}

static int shim_shm_open(const char *name, int oflag, ...) {
  (void)name;
  (void)oflag;
  errno = EACCES;
  return -1;
}

#define DYLD_INTERPOSE(replacement, replacee)                                        \
  __attribute__((used)) static struct {                                              \
    const void *replacement;                                                         \
    const void *replacee;                                                            \
  } _interpose_##replacee __attribute__((section("__DATA,__interpose"))) = {         \
      (const void *)(unsigned long)&replacement, (const void *)(unsigned long)&replacee};

DYLD_INTERPOSE(shim_shmget, shmget)
DYLD_INTERPOSE(shim_shmat, shmat)
DYLD_INTERPOSE(shim_shmdt, shmdt)
DYLD_INTERPOSE(shim_shmctl, shmctl)
DYLD_INTERPOSE(shim_shm_open, shm_open)
DYLD_INTERPOSE(shim_semget, semget)
DYLD_INTERPOSE(shim_semctl, semctl)
DYLD_INTERPOSE(shim_semop, semop)
