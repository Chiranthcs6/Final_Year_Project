def remove_overlapping_passes(passes):
    if not passes:
        return []

    passes = sorted(passes, key=lambda x: x.rise_time.tt)
    result = []

    for current_pass in passes:
        should_add = True

        for i, existing_pass in enumerate(result):
            if passes_overlap(existing_pass, current_pass):
                if current_pass.max_elevation > existing_pass.max_elevation:
                    result[i] = current_pass
                should_add = False
                break

        if should_add:
            conflicted_indices = []
            for i, existing_pass in enumerate(result):
                if passes_overlap(current_pass, existing_pass):
                    if current_pass.max_elevation > existing_pass.max_elevation:
                        conflicted_indices.append(i)
                    else:
                        should_add = False
                        break

            if should_add:
                for i in reversed(conflicted_indices):
                    result.pop(i)
                result.append(current_pass)

    return sorted(result, key=lambda x: x.rise_time.tt)

def passes_overlap(pass1, pass2):
    gap_minutes = 1 / (24 * 60)

    pass1_end = pass1.set_time.tt + gap_minutes
    pass2_start = pass2.rise_time.tt
    pass2_end = pass2.set_time.tt + gap_minutes  
    pass1_start = pass1.rise_time.tt

    return (pass1_end > pass2_start) and (pass2_end > pass1_start)

